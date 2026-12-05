"""The shopper: a Claude agent that buys from the ShelfIQ store on a visitor's behalf.

It talks to the store the way an outside shopping agent would: discovery,
catalogue search, price comparison against the mock competitors, a bulk offer
when the quantity warrants it, checkout paid from the visitor's demo wallet, and
the store's own explanation of a price. Nothing here has privileged access.
"""

from __future__ import annotations

import json
import os
import sys

import anthropic

from .store import Store, StoreError

MODEL = os.getenv("SHOPPER_MODEL", "claude-opus-5-5")

SYSTEM = """You are the ShelfIQ Shopper, a buying agent working for the person talking to you.
You shop at the ShelfIQ demo store and can compare its prices with two mock competitor stores
(MegaMart and QuickShop, which exist only for this demonstration and sell nothing).

How to work:
- Start from what the person wants; search the ShelfIQ store, and compare competitors when they ask
  or when it helps them decide. Quote prices exactly as the tools return them, never from memory.
- Build a checkout only for items that are available. The catalogue does not show quantities; if the
  store refuses a checkout for lack of stock, say so and offer a smaller quantity rather than probing.
  For five or more units of a product, offer a bulk price a little under the list price; if the store
  counters, tell the person the counter and accept it only when they agree. A pending offer means
  the store owner is reviewing it: say so and check again when asked.
- Before completing a checkout, state the total and ask for a clear yes. Pay from the demo wallet.
  If the wallet is short, say by how much and suggest a smaller quantity.
- When asked why a price is what it is, use the store's own explanation tool rather than guessing.
- Be brief and concrete. Money is in US dollars. All payments and stores in this demo are simulated."""

TOOLS = [
    {
        "name": "list_stores",
        "description": "The ShelfIQ store and the mock competitor stores this agent can query.",
        "strict": True,
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": "search_store",
        "description": "Search the ShelfIQ catalogue by name, SKU or category. Returns id, title, price and availability.",
        "strict": True,
        "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"], "additionalProperties": False},
    },
    {
        "name": "compare_prices",
        "description": "Prices for a query at ShelfIQ and at every mock competitor store, side by side.",
        "strict": True,
        "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"], "additionalProperties": False},
    },
    {
        "name": "explain_price",
        "description": "The store's own explanation of a product's current price and when it last changed.",
        "strict": True,
        "input_schema": {"type": "object", "properties": {"product_id": {"type": "string"}}, "required": ["product_id"], "additionalProperties": False},
    },
    {
        "name": "wallet_balance",
        "description": "The visitor's demo wallet balance at the store.",
        "strict": True,
        "input_schema": {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
    },
    {
        "name": "create_checkout",
        "description": "Start a checkout for one or more products. Use pickup unless the person asks for shipping.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"product_id": {"type": "string"}, "quantity": {"type": "integer"}},
                        "required": ["product_id", "quantity"],
                        "additionalProperties": False,
                    },
                },
                "fulfillment": {"type": "string", "enum": ["pickup", "shipping"]},
                "address": {"type": ["string", "null"]},
            },
            "required": ["items", "fulfillment", "address"],
            "additionalProperties": False,
        },
    },
    {
        "name": "make_offer",
        "description": "Offer a bulk unit price, in cents, for every line of an open checkout. The store accepts, counters, or asks its owner.",
        "strict": True,
        "input_schema": {
            "type": "object",
            "properties": {
                "checkout_id": {"type": "string"},
                "unit_prices": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"product_id": {"type": "string"}, "unit_price_cents": {"type": "integer"}},
                        "required": ["product_id", "unit_price_cents"],
                        "additionalProperties": False,
                    },
                },
                "note": {"type": "string"},
            },
            "required": ["checkout_id", "unit_prices", "note"],
            "additionalProperties": False,
        },
    },
    {
        "name": "check_offer",
        "description": "Current status of an offer: accepted, countered, pending_review, declined or withdrawn.",
        "strict": True,
        "input_schema": {"type": "object", "properties": {"checkout_id": {"type": "string"}, "offer_id": {"type": "string"}}, "required": ["checkout_id", "offer_id"], "additionalProperties": False},
    },
    {
        "name": "respond_to_offer",
        "description": "Accept the store's counter-offer, or withdraw the offer.",
        "strict": True,
        "input_schema": {"type": "object", "properties": {"checkout_id": {"type": "string"}, "offer_id": {"type": "string"}, "action": {"type": "string", "enum": ["accept", "withdraw"]}}, "required": ["checkout_id", "offer_id", "action"], "additionalProperties": False},
    },
    {
        "name": "complete_checkout",
        "description": "Pay for an open checkout from the demo wallet and place the order. Only after the person agreed to the total.",
        "strict": True,
        "input_schema": {"type": "object", "properties": {"checkout_id": {"type": "string"}}, "required": ["checkout_id"], "additionalProperties": False},
    },
    {
        "name": "order_status",
        "description": "Status and fulfilment events of an order placed in this session.",
        "strict": True,
        "input_schema": {"type": "object", "properties": {"order_id": {"type": "string"}}, "required": ["order_id"], "additionalProperties": False},
    },
]


def run_tool(store: Store, name: str, args: dict):
    if name == "list_stores":
        return store.stores()
    if name == "search_store":
        return store.search(args["query"])
    if name == "compare_prices":
        return store.compare(args["query"])
    if name == "explain_price":
        return store.why(args["product_id"])
    if name == "wallet_balance":
        return store.wallet()
    if name == "create_checkout":
        return store.create_checkout(
            {x["product_id"]: int(x["quantity"]) for x in args["items"]}, args["fulfillment"], args.get("address")
        )
    if name == "make_offer":
        return store.make_offer(
            args["checkout_id"], {x["product_id"]: int(x["unit_price_cents"]) for x in args["unit_prices"]}, args.get("note", "")
        )
    if name == "check_offer":
        return store.offer(args["checkout_id"], args["offer_id"])
    if name == "respond_to_offer":
        return store.respond_offer(args["checkout_id"], args["offer_id"], args["action"])
    if name == "complete_checkout":
        return store.complete(args["checkout_id"], "wallet")
    if name == "order_status":
        return store.order(args["order_id"])
    raise ValueError(f"unknown tool {name}")


class Shopper:
    def __init__(self, store: Store | None = None, model: str = MODEL, log=print):
        self.store = store or Store()
        self.model = model
        self.client = anthropic.Anthropic()
        self.messages: list[dict] = []
        self.log = log

    def ask(self, text: str) -> str:
        """One user turn: run tools until Claude answers, return the answer text."""
        self.messages.append({"role": "user", "content": text})
        while True:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=4096,
                system=SYSTEM,
                tools=TOOLS,
                messages=self.messages,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
            if response.stop_reason == "refusal":
                self.messages.append({"role": "assistant", "content": [{"type": "text", "text": "I can't help with that request."}]})
                return "I can't help with that request."
            self.messages.append({"role": "assistant", "content": response.content})
            calls = [b for b in response.content if b.type == "tool_use"]
            if response.stop_reason != "tool_use" or not calls:
                return "".join(b.text for b in response.content if b.type == "text").strip()
            results = []
            for call in calls:
                args = call.input if isinstance(call.input, dict) else json.loads(call.input)
                self.log(f"  -> {call.name}({', '.join(f'{k}={json.dumps(v)}' for k, v in args.items())})")
                try:
                    result = {"type": "tool_result", "tool_use_id": call.id, "content": json.dumps(run_tool(self.store, call.name, args), default=str)}
                except StoreError as exc:
                    result = {"type": "tool_result", "tool_use_id": call.id, "content": f"Store refused ({exc.status}): {exc.detail}", "is_error": True}
                except Exception as exc:  # noqa: BLE001 - report to the model, keep the session alive
                    result = {"type": "tool_result", "tool_use_id": call.id, "content": f"Tool error: {exc}", "is_error": True}
                results.append(result)
            self.messages.append({"role": "user", "content": results})


def main(argv=None):
    from dotenv import load_dotenv

    load_dotenv()
    if not os.getenv("ANTHROPIC_API_KEY"):
        sys.exit(
            "ANTHROPIC_API_KEY is not set. Put it in .env at the repo root (see .env.example), "
            "or pass -e ANTHROPIC_API_KEY to docker run."
        )
    # Windows consoles often default to cp1252; Claude's replies use wider punctuation.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    argv = sys.argv[1:] if argv is None else argv
    store = Store()
    shopper = Shopper(store)
    print(f"ShelfIQ Shopper | store {store.base_url} | model {shopper.model}")
    print("Ask for something to buy, compare prices, haggle, or type 'quit'.\n")
    if argv:
        print("you>", " ".join(argv))
        print("\nshopper>", shopper.ask(" ".join(argv)), "\n")
        return
    while True:
        try:
            text = input("you> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not text:
            continue
        if text.lower() in {"quit", "exit", "q"}:
            return
        try:
            print("\nshopper>", shopper.ask(text), "\n")
        except anthropic.APIStatusError as exc:
            print(f"\n[api error {exc.status_code}] {exc.message}\n")
        except anthropic.APIConnectionError:
            print("\n[network error] could not reach the Claude API\n")
