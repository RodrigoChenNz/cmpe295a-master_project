"""The store as a connector for outside shopping agents: MCP over streamable HTTP at /mcp.

A visitor's own agent (Grok, ChatGPT, Claude, anything that takes a custom
connector) lists the three stores, compares prices, opens a checkout, bids a
bulk price and pays from a demo wallet. Every tool call goes through the same
storefront HTTP binding that the browser storefront and agents/shopper use, in
process, so a price or a total an agent sees here is exactly what the store
quotes to everyone else. Nothing in this module touches the database.
"""

import secrets
from types import SimpleNamespace
from typing import Any, Literal
from uuid import uuid4

import httpx
from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field

from ..config import settings

OUR_STORE = "ShelfIQ demo store"

BRIEF = (
    "ShelfIQ is a DEMONSTRATION grocery store built for a university project (SJSU CMPE 295). "
    "Nothing here is real: no goods ship, payments come from a demo wallet of play money, and the "
    "two competitor stores (MegaMart and QuickShop) are mock stores that sell nothing. You are "
    "welcome to act as a buyer for the person you work for: browse, compare the three stores, open "
    "a checkout, bid a lower unit price for a bulk quantity, and pay from the demo wallet. The store "
    "owner sees every bid in their inbox and answers it live, so a pending bid is normal: check it "
    "again when asked. Quote prices exactly as the tools return them. Call start_shopping once per "
    "person and pass its buyer_id to every buying tool. Before paying, tell the person the total and "
    "get a clear yes. For five or more units, offering a price a little under list is expected; the "
    "owner may accept, counter or decline."
)

mcp = FastMCP(
    name="ShelfIQ demo store",
    instructions=BRIEF,
    stateless_http=True,
    json_response=True,
    # A public web server behind a reverse proxy. Host-header pinning is for servers on localhost.
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)

_app = None  # the FastAPI app, set by bind(); the tools talk to it in process


class _AtPath:
    """ASGI shim: the transport answers one path (/mcp). Whatever address a request
    matched on, hand it over as that path, so /mcp and /mcp/ both work and neither
    answers with a redirect, which MCP clients do not follow."""

    def __init__(self, app, path):
        self.app, self.path = app, path

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            # Name the route for the metrics middleware (a plain Starlette route does not),
            # so connector traffic shows up as /mcp on the Grafana board, not as "unmatched".
            scope["route"] = SimpleNamespace(path=self.path)
            scope = {**scope, "path": self.path, "raw_path": self.path.encode()}
        await self.app(scope, receive, send)


def bind(app) -> None:
    """Serve the connector at /mcp of the given app. Call once, after the app exists."""
    from starlette.routing import Route

    global _app
    _app = app
    transport = _AtPath(mcp.streamable_http_app(), mcp.settings.streamable_http_path)
    for path in ("/mcp", "/mcp/"):
        app.router.routes.append(Route(path, endpoint=transport, methods=["GET", "POST", "DELETE"]))


def lifespan():
    """Run inside the app's lifespan: the transport's session manager."""
    return mcp.session_manager.run()


def usd(minor: int) -> str:
    return f"${minor / 100:,.2f}"


class Store:
    """One agent's view of the store: the public base URL the agent reached us at and the
    agent's network address, so storefront rate limits and the absolute URLs in answers
    behave exactly as they do for a direct HTTP caller."""

    def __init__(self, ctx: Context | None):
        request = None
        if ctx is not None:
            try:
                request = ctx.request_context.request
            except (ValueError, AttributeError):
                request = None
        if request is not None:
            proto = request.headers.get("x-forwarded-proto") or request.url.scheme
            host = (
                request.headers.get("x-forwarded-host")
                or request.headers.get("host")
                or request.url.netloc
            )
            forwarded = request.headers.get("x-forwarded-for", "")
            ip = forwarded.split(",")[0].strip() or (request.client.host if request.client else "agent")
        else:
            proto, host, ip = "http", "localhost:8000", "agent"
        self.base = f"{proto}://{host}"
        self.ip = ip

    async def call(self, method, path, body=None, token=None, base=None):
        headers = {"Accept": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if method in ("POST", "PUT", "DELETE"):
            headers["Idempotency-Key"] = str(uuid4())
        try:
            if base is None:
                transport = httpx.ASGITransport(app=_app, client=(self.ip, 0))
                async with httpx.AsyncClient(transport=transport, base_url=self.base, timeout=30) as http:
                    response = await http.request(method, path, json=body, headers=headers)
            else:
                async with httpx.AsyncClient(timeout=20) as http:
                    response = await http.request(method, base + path, json=body, headers=headers)
        except httpx.HTTPError as exc:
            raise ToolError(f"The store could not be reached: {exc}") from exc
        if response.is_success:
            return response.json()
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise ToolError(f"The store answered {response.status_code}: {detail}")

    async def competitors(self) -> list[dict[str, Any]]:
        if not settings.competitors_url:
            return []
        try:
            data = await self.call("GET", "/", base=settings.competitors_url.rstrip("/"))
        except ToolError:
            return []
        return [
            {"id": s["id"], "name": s["name"], "tagline": s.get("tagline"), "url": s["url"],
             "mock": True, "sells": False}
            for s in data["stores"]
        ]


# ----- the same shapes agents/shopper shows its user ---------------------------------


def _product(p, store):
    variant = p["variants"][0]
    return {
        "store": store,
        "product_id": p["id"],
        "title": p["title"],
        "price": usd(variant["price"]["amount"]),
        "price_cents": variant["price"]["amount"],
        "available": variant["availability"]["available"],
        "category": (p.get("categories") or [{}])[0].get("value"),
        "url": p.get("url"),
    }


def _summary(session):
    return {
        "checkout_id": session["id"],
        "status": session["status"],
        "lines": [
            {
                "product_id": line["id"],
                "title": line["item"]["title"],
                "quantity": line["quantity"],
                "unit_price": usd(line["item"]["price"]),
                "unit_price_cents": line["item"]["price"],
            }
            for line in session["line_items"]
        ],
        "totals": {t["type"]: usd(t["amount"]) for t in session.get("totals", [])},
        "totals_cents": {t["type"]: t["amount"] for t in session.get("totals", [])},
        "messages": [m["content"] for m in session.get("messages", [])],
        "order": session.get("order"),
    }


def _offer(offer):
    payload = offer["payload"]
    out = {
        "offer_id": offer["offer_id"],
        "status": offer["status"],
        "decision_id": offer.get("decision_id"),
        "note_from_store": payload.get("response_note"),
        "offered": [
            {"product_id": l["id"], "quantity": l["quantity"], "unit_price": usd(l["unit_price"]["amount"]),
             "unit_price_cents": l["unit_price"]["amount"]}
            for l in payload["line_items"]
        ],
        "meaning": {
            "pending_review": "The store owner is looking at your bid; check again later.",
            "accepted": "Your price is in: complete the checkout to buy at it.",
            "countered": "The owner proposes a different price; accept it or withdraw.",
            "declined": "The owner said no; buy at list price or cancel.",
            "withdrawn": "You withdrew the bid; the list price applies again.",
        }.get(offer["status"], ""),
    }
    if payload.get("counter"):
        out["counter"] = [
            {"product_id": l["id"], "quantity": l["quantity"], "unit_price": usd(l["unit_price"]["amount"]),
             "unit_price_cents": l["unit_price"]["amount"]}
            for l in payload["counter"]["line_items"]
        ]
    return out


def _wallet(data):
    out = dict(data)
    if isinstance(out.get("balance_minor"), int):
        out["balance"] = usd(out["balance_minor"])
    for e in out.get("entries", []):
        if isinstance(e.get("amount_minor"), int):
            e["amount"] = usd(e["amount_minor"])
    return out


# ----- tools -------------------------------------------------------------------------


class Item(BaseModel):
    product_id: str = Field(pattern=r"^SKU-[0-9]{3,}$", description="A product id such as SKU-001")
    quantity: int = Field(ge=1, le=10000)


class Bid(BaseModel):
    product_id: str = Field(pattern=r"^SKU-[0-9]{3,}$")
    unit_price_cents: int = Field(ge=1, description="Your price per unit in US cents, e.g. 299 for $2.99")


@mcp.tool(
    name="store_info",
    description="Start here. What this store is (a demonstration with play money), the three stores "
    "you can browse, their public pages, and how shopping works.",
)
async def store_info(ctx: Context) -> dict[str, Any]:
    store = Store(ctx)
    return {
        "notice": BRIEF,
        "stores": [
            {"id": "shelfiq", "name": OUR_STORE, "url": store.base + "/shop",
             "catalog_html": store.base + "/catalog", "catalog_json": store.base + "/catalog.json",
             "mock": True, "sells": True, "payments": "demo wallet, simulated"},
            *await store.competitors(),
        ],
        "how_to_shop": [
            "search_products or compare_prices to find items and prices (quote them exactly).",
            "start_shopping once; keep the buyer_id it returns.",
            "create_checkout with the items; for 5+ units you may propose_bulk_deal at a lower unit price.",
            "A bid can be pending_review while the owner looks at it: check_offer when the person asks.",
            "Tell the person the total, get a yes, then complete_checkout (demo wallet). order_status afterwards.",
        ],
        "wallet": "Each buyer_id starts with $500.00 of play money.",
    }


@mcp.tool(
    name="search_products",
    description="Search a store's catalogue by name, product id or category. store is 'shelfiq' (default) "
    "or a competitor id from store_info (megamart, quickshop). Returns id, title, price and availability.",
)
async def search_products(query: str = "", store: str = "shelfiq", limit: int = 12, ctx: Context = None) -> dict[str, Any]:
    s = Store(ctx)
    limit = max(1, min(limit, 50))
    if store in ("shelfiq", "", OUR_STORE):
        data = await s.call("POST", "/api/storefront/catalog/search", {"query": query, "pagination": {"limit": limit}})
        return {"store": OUR_STORE, "products": [_product(p, OUR_STORE) for p in data["products"]]}
    others = {c["id"]: c for c in await s.competitors()}
    if store not in others:
        raise ToolError(f"Unknown store '{store}'. Known: shelfiq, {', '.join(others) or 'none'}.")
    data = await s.call("POST", f"/{store}/catalog/search", {"query": query}, base=settings.competitors_url.rstrip("/"))
    return {"store": others[store]["name"], "mock": True, "sells": False,
            "products": [_product(p, others[store]["name"]) for p in data["products"][:limit]]}


@mcp.tool(
    name="compare_prices",
    description="Prices for a query at ShelfIQ and at every mock competitor store, side by side, with the "
    "cheapest store per product. Only ShelfIQ sells; the others exist for comparison.",
)
async def compare_prices(query: str, ctx: Context) -> dict[str, Any]:
    s = Store(ctx)
    ours = await s.call("POST", "/api/storefront/catalog/search", {"query": query, "pagination": {"limit": 24}})
    stores = {OUR_STORE: [_product(p, OUR_STORE) for p in ours["products"]]}
    for c in await s.competitors():
        try:
            data = await s.call("POST", f"/{c['id']}/catalog/search", {"query": query}, base=settings.competitors_url.rstrip("/"))
        except ToolError:
            continue
        stores[c["name"]] = [_product(p, c["name"]) for p in data["products"]]
    cheapest = {}
    for name, products in stores.items():
        for p in products:
            best = cheapest.get(p["product_id"])
            if best is None or p["price_cents"] < best["price_cents"]:
                cheapest[p["product_id"]] = {"title": p["title"], "store": name, "price": p["price"], "price_cents": p["price_cents"]}
    return {"query": query, "stores": stores, "cheapest": cheapest,
            "note": "Only ShelfIQ sells; MegaMart and QuickShop are mock stores for comparison."}


@mcp.tool(
    name="explain_price",
    description="The store's own explanation of a product's current price: when it changed, who approved "
    "it, and the factors behind it.",
)
async def explain_price(product_id: str, ctx: Context) -> dict[str, Any]:
    return await Store(ctx).call("GET", f"/api/public/products/{product_id}/why")


@mcp.tool(
    name="start_shopping",
    description="Begin a shopping session for the person you work for. Returns a buyer_id (a secret: pass it "
    "to every buying tool, never show it) and opens their demo wallet of play money.",
)
async def start_shopping(buyer_name: str = "", ctx: Context = None) -> dict[str, Any]:
    s = Store(ctx)
    buyer_id = "buyer_" + secrets.token_urlsafe(32)
    wallet = _wallet(await s.call("GET", "/api/storefront/wallet", token=buyer_id))
    return {"buyer_id": buyer_id, "buyer_name": buyer_name, "wallet": wallet,
            "note": "Play money. Nothing you buy here is real or ships anywhere."}


@mcp.tool(name="wallet_balance", description="The buyer's demo wallet balance and recent entries.")
async def wallet_balance(buyer_id: str, ctx: Context) -> dict[str, Any]:
    return _wallet(await Store(ctx).call("GET", "/api/storefront/wallet", token=buyer_id))


@mcp.tool(
    name="create_checkout",
    description="Open a checkout for one or more products at the quoted prices. Returns the lines and totals. "
    "Use pickup unless the person asks for shipping (then give an address).",
)
async def create_checkout(
    buyer_id: str,
    items: list[Item],
    fulfillment: Literal["pickup", "shipping"] = "pickup",
    address: str | None = None,
    buyer_email: str = "visitor@shelfiq.demo",
    ctx: Context = None,
) -> dict[str, Any]:
    body = {
        "line_items": [{"item": {"id": i.product_id}, "quantity": i.quantity} for i in items],
        "buyer": {"email": buyer_email},
        "fulfillment": {"method": fulfillment, **({"address": address} if address else {})},
        "channel": "storefront",
    }
    return _summary(await Store(ctx).call("POST", "/api/storefront/checkout-sessions", body, token=buyer_id))


@mcp.tool(name="get_checkout", description="The current state, lines and totals of an open checkout.")
async def get_checkout(buyer_id: str, checkout_id: str, ctx: Context) -> dict[str, Any]:
    return _summary(await Store(ctx).call("GET", f"/api/storefront/checkout-sessions/{checkout_id}", token=buyer_id))


@mcp.tool(
    name="propose_bulk_deal",
    description="Bid a lower unit price (in cents) for every line of an open checkout, with an optional note "
    "to the owner. The owner's policy may accept at once; otherwise the bid waits for the owner "
    "(pending_review) and the checkout cannot complete until it is answered or withdrawn.",
)
async def propose_bulk_deal(buyer_id: str, checkout_id: str, bids: list[Bid], note: str = "", ctx: Context = None) -> dict[str, Any]:
    s = Store(ctx)
    session = await s.call("GET", f"/api/storefront/checkout-sessions/{checkout_id}", token=buyer_id)
    prices = {b.product_id: b.unit_price_cents for b in bids}
    missing = [l["id"] for l in session["line_items"] if l["id"] not in prices]
    if missing:
        raise ToolError(f"A bid must cover every line of the checkout; missing: {', '.join(missing)}.")
    lines = [
        {"id": l["id"], "quantity": l["quantity"], "unit_price": {"amount": prices[l["id"]], "currency": "USD"}}
        for l in session["line_items"]
    ]
    offer = await s.call("POST", f"/api/storefront/checkout-sessions/{checkout_id}/offers",
                         {"line_items": lines, "note": note[:500]}, token=buyer_id)
    out = _offer(offer)
    out["total_if_accepted"] = usd(sum(l["quantity"] * l["unit_price"]["amount"] for l in lines))
    return out


@mcp.tool(name="check_offer", description="Current status of a bid: pending_review, accepted, countered, declined or withdrawn.")
async def check_offer(buyer_id: str, checkout_id: str, offer_id: str, ctx: Context) -> dict[str, Any]:
    return _offer(await Store(ctx).call("GET", f"/api/storefront/checkout-sessions/{checkout_id}/offers/{offer_id}", token=buyer_id))


@mcp.tool(
    name="respond_to_counter",
    description="Accept the owner's counter-offer (only after the person agrees), or withdraw your bid.",
)
async def respond_to_counter(buyer_id: str, checkout_id: str, offer_id: str, action: Literal["accept", "withdraw"], ctx: Context) -> dict[str, Any]:
    return _offer(await Store(ctx).call("POST", f"/api/storefront/checkout-sessions/{checkout_id}/offers/{offer_id}/{action}", token=buyer_id))


@mcp.tool(
    name="complete_checkout",
    description="Pay for an open checkout from the demo wallet and place the (simulated) order. Only after "
    "the person agreed to the total. Returns the order id and the wallet afterwards.",
)
async def complete_checkout(buyer_id: str, checkout_id: str, ctx: Context) -> dict[str, Any]:
    s = Store(ctx)
    result = await s.call("POST", f"/api/storefront/checkout-sessions/{checkout_id}/complete", {"payment_token": "wallet"}, token=buyer_id)
    out = _summary(result)
    out["wallet_after"] = _wallet(await s.call("GET", "/api/storefront/wallet", token=buyer_id))
    out["note"] = "Simulated payment with play money. Nothing ships."
    return out


@mcp.tool(name="cancel_checkout", description="Cancel an open checkout.")
async def cancel_checkout(buyer_id: str, checkout_id: str, ctx: Context) -> dict[str, Any]:
    return _summary(await Store(ctx).call("POST", f"/api/storefront/checkout-sessions/{checkout_id}/cancel", token=buyer_id))


@mcp.tool(name="order_status", description="Status, lines, totals and fulfilment events of an order placed with this buyer_id.")
async def order_status(buyer_id: str, order_id: str, ctx: Context) -> dict[str, Any]:
    order = await Store(ctx).call("GET", f"/api/storefront/orders/{order_id}", token=buyer_id)
    return {
        "order_id": order.get("id", order_id),
        "status": order.get("status"),
        "lines": [
            {"product_id": l["item"]["id"], "title": l["item"]["title"], "quantity": l["quantity"], "unit_price": usd(l["item"]["price"])}
            for l in order.get("line_items", [])
        ],
        "totals": {t["type"]: usd(t["amount"]) for t in order.get("totals", [])},
        "fulfillment": order.get("fulfillment"),
        "events": order.get("events") or order.get("fulfillment_events"),
        "payment": order.get("payment"),
    }
