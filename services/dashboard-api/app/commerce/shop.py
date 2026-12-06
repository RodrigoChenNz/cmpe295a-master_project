"""Public, no-login pages of the store: for people with a browser and for agents that
browse the web for them (Muse, Grok, ChatGPT, Claude). Server-rendered HTML with the
same catalogue and prices the storefront API quotes, a JSON twin, the product pages
the catalogue links to, and llms.txt / robots.txt pointing agents at the three stores
and the connector. Nothing here is behind the console's sign-in.
"""

import html

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse

from .. import cache, db
from ..config import settings
from . import catalog
from .common import enabled, rate_limit

router = APIRouter(tags=["public-shop"], dependencies=[Depends(rate_limit)])

STORE = "ShelfIQ demo store"
NOTICE = (
    "Demonstration store from a San José State University project. The prices are the live output "
    "of the store's pricing agent and its owner's decisions; payments are play money from a demo "
    "wallet and nothing ships. AI agents are welcome to browse and to shop here on a person's behalf."
)
LISTED = catalog.QUERY + (
    " AND (online_price IS NOT NULL OR EXISTS(SELECT 1 FROM price_history WHERE product_id=p.product_id))"
)

STYLE = """
body{font:16px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:0;color:#142e25;background:#fafaf7}
main{max-width:960px;margin:0 auto;padding:24px 20px 48px}
h1{font-size:28px;margin:0 0 4px}h2{font-size:20px;margin:28px 0 8px}
.notice{background:#eef6f1;border:1px solid #cfe3d7;border-radius:8px;padding:12px 14px;margin:14px 0}
table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:8px 10px;border-bottom:1px solid #e3e6e1;vertical-align:middle}
th{font-size:13px;text-transform:uppercase;letter-spacing:.04em;color:#5b6b63}
td.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
img.thumb{width:48px;height:36px;object-fit:contain;background:#fff;border:1px solid #e3e6e1;border-radius:4px}
img.hero{width:256px;height:192px;object-fit:contain;background:#fff;border:1px solid #e3e6e1;border-radius:8px}
a{color:#1c5547}.muted{color:#5b6b63}.out{color:#8a2d2d}
code{background:#eef0ec;padding:1px 5px;border-radius:4px;font-size:14px}
ul.plain{padding-left:18px}
"""


def base_of(request: Request) -> str:
    return str(request.base_url).rstrip("/")


def esc(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


def page(title: str, body: str, base: str) -> HTMLResponse:
    return HTMLResponse(
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>{esc(title)}</title><style>{STYLE}</style></head><body><main>"
        f"<p class=\"muted\"><a href=\"{base}/shop\">{STORE}</a> · "
        f"<a href=\"{base}/shop/catalog.json\">catalogue as JSON</a> · "
        f"<a href=\"{base}/llms.txt\">for AI agents</a></p>"
        f"{body}</main></body></html>"
    )


async def listed_rows():
    async with db.pool().acquire() as conn:
        await enabled(conn)
        return await conn.fetch(LISTED + " ORDER BY product_id")


async def competitors() -> list[dict]:
    """The mock competitor stores, with the public addresses they publish for themselves."""
    if not settings.competitors_url:
        return []

    async def fetch():
        import httpx

        try:
            async with httpx.AsyncClient(timeout=5) as http:
                r = await http.get(settings.competitors_url.rstrip("/") + "/")
                r.raise_for_status()
                return [{"id": s["id"], "name": s["name"], "url": s["url"], "tagline": s.get("tagline", "")} for s in r.json()["stores"]]
        except Exception:  # noqa: BLE001 - the competitors are optional
            return []

    return await cache.remember("shop:competitors", 60, fetch)


def price_of(p) -> int:
    return p["variants"][0]["price"]["amount"]


def money(cents: int) -> str:
    return f"${cents / 100:,.2f}"


@router.get("/shop", response_class=HTMLResponse)
async def shop(request: Request):
    base = base_of(request)
    try:
        rows = await listed_rows()
    except HTTPException as exc:
        return page(STORE, f"<h1>{STORE}</h1><p class=\"notice\">{esc(exc.detail)}</p>", base)
    products = [catalog.product(r, base) for r in rows]
    others = await competitors()
    lines = []
    for p in products:
        v = p["variants"][0]
        picture = p["media"][0]["url"] if p["media"] else ""
        avail = "in stock" if v["availability"]["available"] else "<span class=\"out\">out of stock</span>"
        cat = p["categories"][0]["value"] if p["categories"] else ""
        lines.append(
            f"<tr><td>{f'<img class=thumb src={esc(picture)} alt=>' if picture else ''}</td>"
            f"<td><a href=\"{esc(p['url'])}\">{esc(p['title'])}</a><br><span class=\"muted\">{esc(p['id'])}</span></td>"
            f"<td>{esc(cat)}</td><td class=\"num\">{money(price_of(p))}</td><td>{avail}</td></tr>"
        )
    comp = "".join(
        f"<li><a href=\"{esc(c['url'] + '/catalog')}\">{esc(c['name'])}</a> <span class=\"muted\">{esc(c['tagline'])}</span></li>"
        for c in others
    )
    body = (
        f"<h1>{STORE}</h1><p class=\"muted\">{len(products)} products, priced today.</p>"
        f"<div class=\"notice\">{esc(NOTICE)}</div>"
        f"<table><thead><tr><th></th><th>Product</th><th>Category</th><th>Price</th><th>Availability</th></tr></thead>"
        f"<tbody>{''.join(lines)}</tbody></table>"
        + (f"<h2>Compare with the mock competitors</h2><ul class=\"plain\">{comp}</ul>" if comp else "")
        + "<h2>For AI agents</h2><ul class=\"plain\">"
        f"<li>Connector (MCP, streamable HTTP, no login): <code>{base}/mcp</code>. It lists the stores, compares prices, "
        "opens a checkout, takes a bulk-price bid for the owner to answer, and pays from a demo wallet.</li>"
        f"<li>Catalogue as JSON: <code>{base}/shop/catalog.json</code>; search: <code>POST {base}/api/storefront/catalog/search</code> "
        "with <code>{\"query\": \"milk\"}</code>.</li>"
        f"<li>Overview for agents: <code>{base}/llms.txt</code>.</li></ul>"
    )
    return page(STORE, body, base)


@router.get("/shop/catalog.json")
async def shop_json(request: Request):
    base = base_of(request)
    rows = await listed_rows()
    return {
        "store": STORE,
        "notice": NOTICE,
        "mock": True,
        "products": [catalog.product(r, base) for r in rows],
        "competitors": [{**c, "catalog": c["url"] + "/catalog", "mock": True, "sells": False} for c in await competitors()],
        "agents": {"mcp": base + "/mcp", "llms_txt": base + "/llms.txt",
                   "search": {"method": "POST", "url": base + "/api/storefront/catalog/search", "body": {"query": "milk"}}},
    }


@router.get("/shop/p/{pid}", response_class=HTMLResponse)
async def product_page(pid: str, request: Request):
    base = base_of(request)
    async with db.pool().acquire() as conn:
        await enabled(conn)
        row = await conn.fetchrow(LISTED + " AND product_id=$1", pid)
    if not row:
        return HTMLResponse(page("Not found", f"<h1>No such product</h1><p>Nothing is listed as <code>{esc(pid)}</code>. "
                                              f"<a href=\"{base}/shop\">Back to the catalogue</a>.</p>", base).body, status_code=404)
    p = catalog.product(row, base)
    v = p["variants"][0]
    try:
        why = await catalog._why(pid)
    except HTTPException:
        why = {}
    factors = "".join(
        f"<li>{esc(f['label'])}: {'+' if f['usd'] > 0 else '-'}${abs(f['usd']):.2f}</li>" for f in why.get("factors", []) if abs(f["usd"]) >= 0.01
    )
    picture = p["media"][0]["url"] if p["media"] else ""
    body = (
        f"<h1>{esc(p['title'])}</h1><p class=\"muted\">{esc(p['id'])}"
        + (f" · {esc(p['categories'][0]['value'])}" if p["categories"] else "") + "</p>"
        + (f"<img class=\"hero\" src=\"{esc(picture)}\" alt=\"\">" if picture else "")
        + f"<p style=\"font-size:26px;margin:12px 0 4px\"><strong>{money(price_of(p))}</strong> "
        + ("<span class=\"muted\">in stock</span>" if v["availability"]["available"] else "<span class=\"out\">out of stock</span>") + "</p>"
        + f"<p>{esc(p['description']['plain'])}</p>"
        + (f"<h2>Why this price</h2><p>{esc(why.get('sentence'))}</p>" if why.get("sentence") else "")
        + (f"<ul class=\"plain\">{factors}</ul>" if factors else "")
        + f"<div class=\"notice\">{esc(NOTICE)}</div>"
        + f"<p class=\"muted\">Agents: buy this through the connector at <code>{base}/mcp</code> "
        f"(create_checkout with product_id {esc(p['id'])}).</p>"
    )
    return page(p["title"], body, base)


@router.get("/shop/orders/{oid}", response_class=HTMLResponse)
async def order_page(oid: str, request: Request):
    """The permalink a completed checkout hands out. Public view: no amounts, no buyer."""
    base = base_of(request)
    try:
        row = await db.fetchrow("SELECT status,payload FROM orders WHERE order_id=$1::uuid", oid)
    except Exception:  # noqa: BLE001 - not a uuid
        row = None
    if not row:
        return HTMLResponse(page("Order", f"<h1>No such order</h1><p><a href=\"{base}/shop\">Back to the catalogue</a>.</p>", base).body, status_code=404)
    items = sum(x["quantity"] for x in row["payload"].get("line_items", []))
    body = (
        f"<h1>Order received</h1><p>Status: <strong>{esc(row['status'])}</strong>. {items} item(s). "
        "Amounts and details are available to the buyer through the store API or the connector (order_status).</p>"
        f"<div class=\"notice\">{esc(NOTICE)}</div>"
    )
    return page("Order", body, base)


@router.get("/llms.txt", response_class=PlainTextResponse)
async def llms_txt(request: Request):
    base = base_of(request)
    others = await competitors()
    comp = "".join(f"- {c['name']} (mock competitor, sells nothing): {c['url']}/catalog\n" for c in others)
    return (
        f"# {STORE}\n\n> {NOTICE}\n\n"
        "## Browse\n"
        f"- Catalogue (HTML): {base}/shop\n"
        f"- Catalogue (JSON): {base}/shop/catalog.json\n"
        f"- One product: {base}/shop/p/SKU-001\n"
        f"- Why a price is what it is: {base}/api/public/products/SKU-001/why\n"
        f"- Search: POST {base}/api/storefront/catalog/search with {{\"query\": \"milk\"}}\n"
        f"{comp}\n"
        "## Shop (agents)\n"
        f"- MCP connector, streamable HTTP, no login: {base}/mcp\n"
        "- Tools: store_info, search_products, compare_prices, explain_price, start_shopping, create_checkout, "
        "propose_bulk_deal, check_offer, respond_to_counter, complete_checkout, order_status, wallet_balance.\n"
        "- Payment is a demo wallet of play money ($500 per buyer). Bulk bids go to the store owner, who answers live.\n"
    )


@router.get("/robots.txt", response_class=PlainTextResponse)
async def robots():
    return "User-agent: *\nAllow: /shop\nAllow: /llms.txt\nDisallow: /api/\nDisallow: /ucp/\nDisallow: /mcp\n"
