"""HTTP client for the ShelfIQ storefront and the mock competitor stores.

Everything the shopping agent can do is a method here, so the tool layer stays
thin and the same calls can be scripted without a model in the loop.
"""

from __future__ import annotations

import os
import secrets
from uuid import uuid4

import httpx


def usd(minor: int) -> str:
    return f"${minor / 100:,.2f}"


class Store:
    def __init__(
        self,
        base_url: str | None = None,
        competitors_url: str | None = None,
        email: str | None = None,
    ):
        self.base_url = (base_url or os.getenv("SHELFIQ_STORE_URL", "http://localhost:8000")).rstrip("/")
        self.competitors_url = (competitors_url or os.getenv("COMPETITORS_URL", "http://localhost:8100")).rstrip("/")
        self.email = email or os.getenv("SHOPPER_EMAIL", "visitor@shelfiq.demo")
        # A fresh buyer identity per agent session: the store keys carts, offers,
        # orders and the wallet to this token, never to a cookie.
        self.token = os.getenv("SHOPPER_TOKEN") or secrets.token_hex(32)
        self.http = httpx.Client(timeout=20)

    # ----- plumbing -------------------------------------------------------
    def _headers(self):
        return {"Authorization": f"Bearer {self.token}", "Idempotency-Key": str(uuid4())}

    def _call(self, method, path, body=None, base=None):
        response = self.http.request(method, (base or self.base_url) + path, json=body, headers=self._headers())
        if response.is_success:
            return response.json()
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise StoreError(response.status_code, detail if isinstance(detail, str) else str(detail))

    # ----- discovery and catalogue ---------------------------------------
    def profile(self):
        return self._call("GET", "/api/storefront/profile")

    def stores(self):
        ours = {"id": "shelfiq", "name": "ShelfIQ demo store", "url": self.base_url, "mock": False}
        try:
            others = self._call("GET", "/", base=self.competitors_url)["stores"]
        except Exception:  # noqa: BLE001 - competitors are optional
            others = []
        return [ours] + [{**s, "mock": True} for s in others]

    def search(self, query: str, limit: int = 12):
        data = self._call("POST", "/api/storefront/catalog/search", {"query": query, "pagination": {"limit": limit}})
        return [self._product(p, "ShelfIQ demo store") for p in data["products"]]

    def compare(self, query: str):
        """Prices for a query at every mock competitor, plus our own listing."""
        results = {"ShelfIQ demo store": self.search(query)}
        try:
            stores = self._call("GET", "/", base=self.competitors_url)["stores"]
        except Exception:  # noqa: BLE001
            return results
        for store in stores:
            data = self._call("POST", f"/{store['id']}/catalog/search", {"query": query}, base=self.competitors_url)
            results[store["name"]] = [self._product(p, store["name"]) for p in data["products"]]
        return results

    def why(self, product_id: str):
        return self._call("GET", f"/api/public/products/{product_id}/why")

    @staticmethod
    def _product(p, store):
        variant = p["variants"][0]
        return {
            "store": store,
            "id": p["id"],
            "title": p["title"],
            "price": usd(variant["price"]["amount"]),
            "price_minor": variant["price"]["amount"],
            "available": variant["availability"]["available"],
            "category": (p.get("categories") or [{}])[0].get("value"),
        }

    # ----- wallet ---------------------------------------------------------
    def wallet(self):
        return self._call("GET", "/api/storefront/wallet")

    # ----- checkout and negotiation --------------------------------------
    def create_checkout(self, items: dict[str, int], fulfillment: str = "pickup", address: str | None = None):
        body = {
            "line_items": [{"item": {"id": sku}, "quantity": qty} for sku, qty in items.items()],
            "buyer": {"email": self.email},
            "fulfillment": {"method": fulfillment, **({"address": address} if address else {})},
            "channel": "storefront",
        }
        return self._summary(self._call("POST", "/api/storefront/checkout-sessions", body))

    def checkout(self, checkout_id: str):
        return self._summary(self._call("GET", f"/api/storefront/checkout-sessions/{checkout_id}"))

    def make_offer(self, checkout_id: str, unit_prices_minor: dict[str, int], note: str = ""):
        session = self._call("GET", f"/api/storefront/checkout-sessions/{checkout_id}")
        lines = [
            {"id": line["id"], "quantity": line["quantity"], "unit_price": {"amount": unit_prices_minor[line["id"]], "currency": "USD"}}
            for line in session["line_items"]
        ]
        offer = self._call("POST", f"/api/storefront/checkout-sessions/{checkout_id}/offers", {"line_items": lines, "note": note[:500]})
        return self._offer(offer)

    def offer(self, checkout_id: str, offer_id: str):
        return self._offer(self._call("GET", f"/api/storefront/checkout-sessions/{checkout_id}/offers/{offer_id}"))

    def respond_offer(self, checkout_id: str, offer_id: str, action: str):
        return self._offer(self._call("POST", f"/api/storefront/checkout-sessions/{checkout_id}/offers/{offer_id}/{action}"))

    def complete(self, checkout_id: str, payment: str = "wallet"):
        return self._call("POST", f"/api/storefront/checkout-sessions/{checkout_id}/complete", {"payment_token": payment})

    def order(self, order_id: str):
        return self._call("GET", f"/api/storefront/orders/{order_id}")

    @staticmethod
    def _summary(session):
        return {
            "checkout_id": session["id"],
            "status": session["status"],
            "lines": [
                {"id": l["id"], "title": l["item"]["title"], "quantity": l["quantity"], "unit_price": usd(l["item"]["price"]), "unit_price_minor": l["item"]["price"]}
                for l in session["line_items"]
            ],
            "totals": {t["type"]: usd(t["amount"]) for t in session.get("totals", [])},
            "messages": [m["content"] for m in session.get("messages", [])],
            "order": session.get("order"),
        }

    @staticmethod
    def _offer(offer):
        payload = offer["payload"]
        out = {
            "offer_id": offer["offer_id"],
            "status": offer["status"],
            "note_from_store": payload.get("response_note"),
            "offered": [{"id": l["id"], "quantity": l["quantity"], "unit_price": usd(l["unit_price"]["amount"])} for l in payload["line_items"]],
        }
        if payload.get("counter"):
            out["counter"] = [{"id": l["id"], "quantity": l["quantity"], "unit_price": usd(l["unit_price"]["amount"]), "unit_price_minor": l["unit_price"]["amount"]} for l in payload["counter"]["line_items"]]
        return out


class StoreError(Exception):
    def __init__(self, status, detail):
        super().__init__(f"{status}: {detail}")
        self.status = status
        self.detail = detail
