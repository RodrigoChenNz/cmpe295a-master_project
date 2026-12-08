"""Outside agents at the store. The public pages and the MCP connector quote exactly what the
storefront binding quotes (same products, same cents, same totals), a bid made through the
connector lands in the owner's inbox and, once the owner answers, the connector pays the
agreed total from the demo wallet, cent for cent like a direct HTTP buyer."""

import json
import secrets
from uuid import uuid4

import httpx
import pytest

from app import auth
from app.commerce import agent, agent_access
from app.main import app


@pytest.fixture
async def commerce(database):
    db = database
    await db.execute("""TRUNCATE commerce_requests,commerce_rate_limits,commerce_audit,decision_feedback,
        agent_runs,checkout_sessions,purchase_orders,market_observations RESTART IDENTITY CASCADE""")
    await db.execute("UPDATE store_settings SET commerce_enabled=true WHERE id")
    await db.execute("UPDATE products SET online=true WHERE product_id='SKU-001'")
    user = auth.CurrentUser("owner", "Owner", "manager", "owner@example.com")
    app.dependency_overrides[auth.current_user] = lambda: user
    app.dependency_overrides[agent.Actor.__metadata__[0].dependency] = lambda: "owner"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client, db
    app.dependency_overrides.clear()


def headers(token="a" * 48):
    return {"Authorization": "Bearer " + token, "Idempotency-Key": str(uuid4())}


async def tool(name, **args):
    """Call a connector tool as its client would and return the structured result."""
    result = await agent_access.mcp.call_tool(name, args)
    if isinstance(result, tuple):
        result = result[1]
    if isinstance(result, dict):
        return result
    return json.loads(result[0].text)


async def test_public_pages_quote_the_storefront_prices(commerce):
    client, _ = commerce
    search = (await client.post("/api/storefront/catalog/search", json={"query": ""}, headers=headers())).json()
    api = {p["id"]: p["variants"][0]["price"]["amount"] for p in search["products"]}
    assert api == {"SKU-001": 1040}

    as_json = (await client.get("/catalog.json")).json()
    assert {p["id"]: p["variants"][0]["price"]["amount"] for p in as_json["products"]} == api
    assert as_json["agents"]["mcp"] == "http://test/mcp"

    html = await client.get("/catalog")
    assert html.status_code == 200 and "text/html" in html.headers["content-type"]
    assert "Test milk" in html.text and "$10.40" in html.text and "/mcp" in html.text
    product = await client.get("/catalog/SKU-001")
    assert product.status_code == 200 and "$10.40" in product.text and "Initial price" in product.text
    assert (await client.get("/catalog/SKU-404")).status_code == 404
    assert as_json["storefront"] == "http://test/shop", "the interactive storefront for people stays where it was"
    assert "/mcp" in (await client.get("/llms.txt")).text
    assert (await client.get("/robots.txt")).status_code == 200

    via_tool = await tool("search_products", query="milk")
    assert [(p["product_id"], p["price_cents"]) for p in via_tool["products"]] == [("SKU-001", 1040)]
    compared = await tool("compare_prices", query="milk")
    assert compared["cheapest"]["SKU-001"]["price_cents"] == 1040


async def test_connector_bid_reaches_the_inbox_and_pays_the_agreed_total(commerce):
    client, db = commerce
    # The traditional buyer: raw HTTP, as agents/shopper does it. A fresh token: wallets
    # outlive the fixture's truncation, and a reused token would carry an old balance.
    http_token = secrets.token_hex(24)
    cart = {"line_items": [{"item": {"id": "SKU-001"}, "quantity": 5}], "buyer": {"email": "b@example.com"},
            "fulfillment": {"method": "pickup"}, "channel": "storefront"}
    session = (await client.post("/api/storefront/checkout-sessions", json=cart, headers=headers(http_token))).json()
    http_total = next(t["amount"] for t in session["totals"] if t["type"] == "total")

    # The agent through the connector.
    start = await tool("start_shopping", buyer_name="Visitor")
    buyer = start["buyer_id"]
    assert start["wallet"]["balance_minor"] == 50000 and start["wallet"]["balance"] == "$500.00"
    checkout = await tool("create_checkout", buyer_id=buyer, items=[{"product_id": "SKU-001", "quantity": 5}])
    assert checkout["totals_cents"]["total"] == http_total == 5200
    assert checkout["lines"][0]["unit_price_cents"] == 1040

    before = (await client.get("/api/decisions?kind=deal")).json()["total"]
    bid = await tool("propose_bulk_deal", buyer_id=buyer, checkout_id=checkout["checkout_id"],
                     bids=[{"product_id": "SKU-001", "unit_price_cents": 950}], note="Forty-cent bulk discount?")
    assert bid["status"] == "pending_review" and bid["total_if_accepted"] == "$47.50"
    inbox = (await client.get("/api/decisions?kind=deal")).json()
    assert inbox["total"] == before + 1, "the owner sees the agent's bid"
    with pytest.raises(agent_access.ToolError, match="409"):
        await tool("complete_checkout", buyer_id=buyer, checkout_id=checkout["checkout_id"])

    # The owner says yes in the console.
    verdict = await client.post(f"/api/decisions/{bid['decision_id']}/verdict", json={"action": "approve"})
    assert verdict.status_code == 200, verdict.text
    assert (await tool("check_offer", buyer_id=buyer, checkout_id=checkout["checkout_id"], offer_id=bid["offer_id"]))["status"] == "accepted"
    paid = await tool("complete_checkout", buyer_id=buyer, checkout_id=checkout["checkout_id"])
    assert paid["totals_cents"]["total"] == 4750 and paid["order"]
    assert paid["wallet_after"]["balance_minor"] == 50000 - 4750
    order = await tool("order_status", buyer_id=buyer, order_id=paid["order"]["id"])
    assert order["totals"]["total"] == "$47.50" and order["lines"][0]["quantity"] == 5

    # Same scenario by hand over HTTP: the numbers must be identical.
    offer = (await client.post(f"/api/storefront/checkout-sessions/{session['id']}/offers",
                               json={"line_items": [{"id": "SKU-001", "quantity": 5, "unit_price": {"amount": 950, "currency": "USD"}}]},
                               headers=headers(http_token))).json()
    assert offer["status"] == "pending_review"
    assert (await client.post(f"/api/decisions/{offer['decision_id']}/verdict", json={"action": "approve"})).status_code == 200
    done = (await client.post(f"/api/storefront/checkout-sessions/{session['id']}/complete", json={"payment_token": "wallet"},
                              headers=headers(http_token))).json()
    assert next(t["amount"] for t in done["totals"] if t["type"] == "total") == paid["totals_cents"]["total"] == 4750
    wallet = (await client.get("/api/storefront/wallet", headers=headers(http_token))).json()
    assert wallet["balance_minor"] == paid["wallet_after"]["balance_minor"] == 45250


async def test_connector_speaks_mcp_over_http(commerce):
    client, _ = commerce
    mcp_headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}

    async def rpc(method, params=None, id=1):
        body = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if id is not None:
            body["id"] = id
        return await client.post("/mcp", json=body, headers=mcp_headers)

    async with agent_access.lifespan():
        init = await rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "test", "version": "0"}})
        assert init.status_code == 200, init.text
        assert init.json()["result"]["serverInfo"]["name"] == "ShelfIQ demo store"
        assert "DEMONSTRATION" in init.json()["result"]["instructions"]
        assert (await rpc("notifications/initialized", id=None)).status_code in (200, 202)
        tools = (await rpc("tools/list")).json()["result"]["tools"]
        names = {t["name"] for t in tools}
        assert {"store_info", "search_products", "compare_prices", "start_shopping", "create_checkout",
                "propose_bulk_deal", "check_offer", "respond_to_counter", "complete_checkout", "order_status"} <= names
        info = (await rpc("tools/call", {"name": "store_info", "arguments": {}})).json()["result"]
        assert not info.get("isError") and "DEMONSTRATION" in info["content"][0]["text"]
        assert info["structuredContent"]["stores"][0]["url"] == "http://test/shop"
        bad = (await rpc("tools/call", {"name": "search_products", "arguments": {"store": "nowhere"}})).json()["result"]
        assert bad["isError"] and "Unknown store" in bad["content"][0]["text"]
