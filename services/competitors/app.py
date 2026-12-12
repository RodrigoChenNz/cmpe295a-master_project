"""Two mock competitor stores, for the demo and for the nightly market research.

They sell the same catalogue as the store under test at their own markups, with
a deterministic daily jitter, so a given SKU on a given day always has the same
competitor price. Nothing here is a real retailer; the storefront says so.

    GET  /                               the stores and their base URLs
    GET  /prices?skus=SKU-001,SKU-002     every store's price for those SKUs
    GET  /{store}/.well-known/ucp         a minimal, clearly labelled mock profile
    POST /{store}/catalog/search          {"query": "milk"} -> products, UCP shape
    GET  /{store}                         the store's page: name, links, today's catalogue size
    (a browser, or an agent browsing for someone, gets these as HTML pages: Accept: text/html)
    GET  /{store}/catalog                 every product with today's price
    GET  /{store}/catalog/{sku}           one product
"""

import hashlib
import os
from contextlib import asynccontextmanager

import asyncpg
import html

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from retail.calendar import season_factor, today

STORES = {
    "megamart": {
        "name": "MegaMart",
        "tagline": "Everyday low prices (mock competitor)",
        "markup": {"*": 0.30, "Electronics": 0.19, "Clothing": 0.46, "Produce": 0.38, "Dairy": 0.31},
    },
    "quickshop": {
        "name": "QuickShop",
        "tagline": "Open late, around the corner (mock competitor)",
        "markup": {"*": 0.62, "Produce": 0.80, "Dairy": 0.58, "Electronics": 0.34, "Bakery": 0.70},
    },
}
VERSION = "2026-08-25"
pool = None


@asynccontextmanager
async def lifespan(app):
    global pool
    pool = await asyncpg.create_pool(
        os.environ.get(
            "DATABASE_URL", "postgresql://retail:retail_dev_only@localhost:5432/retail_pricing"
        ),
        min_size=1,
        max_size=3,
    )
    try:
        yield
    finally:
        await pool.close()


app = FastAPI(title="ShelfIQ mock competitors", lifespan=lifespan)


def base_url():
    return os.environ.get("COMPETITORS_PUBLIC_URL", "http://localhost:8100").rstrip("/")


def wants_html(request: Request) -> bool:
    """A browser (or an agent browsing for someone) asks for text/html first; API
    clients ask for JSON or anything. Only the former get a page."""
    accept = request.headers.get("accept", "")
    if "text/html" not in accept:
        return False
    return "application/json" not in accept or accept.index("text/html") < accept.index("application/json")


def page(title, body):
    style = (
        "body{font:16px/1.45 system-ui,sans-serif;margin:0;color:#1d2a33;background:#fbfbf9}"
        "main{max-width:900px;margin:0 auto;padding:24px 20px 48px}h1{font-size:26px;margin:0 0 4px}"
        ".notice{background:#f3efe4;border:1px solid #e3d9bf;border-radius:8px;padding:12px 14px;margin:14px 0}"
        "table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:8px 10px;border-bottom:1px solid #e3e6e1}"
        "th{font-size:13px;text-transform:uppercase;letter-spacing:.04em;color:#5b6b63}td.num{text-align:right;white-space:nowrap}"
        "a{color:#1c5547}.muted{color:#5b6b63}"
    )
    return HTMLResponse(
        f"<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        f"<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>{html.escape(title)}</title>"
        f"<style>{style}</style></head><body><main>{body}</main></body></html>"
    )


MOCK_NOTICE = (
    "A mock competitor in the ShelfIQ demonstration. It publishes prices for comparison and sells "
    "nothing; there is no checkout here. The store that sells (with play money) is ShelfIQ."
)


def money(cents):
    return f"${cents / 100:,.2f}"


def jitter(seed):
    """Deterministic value in [-1, 1) from a string."""
    digest = hashlib.sha256(seed.encode()).digest()
    return int.from_bytes(digest[:4], "big") / 2**31 - 1


def ends_in_nine(cents):
    lower = cents if cents % 10 == 9 else (cents // 10) * 10 - 1
    return lower if cents - lower <= 5 else lower + 10


def quote(store, row, day=None):
    """A store's price for one product on one day: cost plus the store's markup
    for the category, a third of the season, and a per-day, per-store, per-SKU
    swing of up to 8% either way. MegaMart lands around our shelf price, above
    it about as often as below; QuickShop is dearer across the board. A quote
    never equals our own shelf price to the cent: identical prices are not what
    a real market looks like, so a tie is nudged a dime away."""
    day = day or today()
    cfg = STORES[store]
    markup = cfg["markup"].get(row["category"], cfg["markup"]["*"])
    factor, _ = season_factor(row["category"], day)
    seasonal = 1 + (factor - 1) * 0.3  # competitors lean into the season too
    swing = jitter(f"{day}:{store}:{row['product_id']}")
    noise = 1 + 0.08 * swing
    cents = ends_in_nine(round(float(row["unit_cost"]) * 100 * (1 + markup) * seasonal * noise))
    ours = row.get("our_price")
    if ours is not None and cents == round(float(ours) * 100):
        cents += 10 if swing >= 0 else -10
    return {"price_minor": max(1, cents), "available": in_stock(store, row["product_id"], day)}


def in_stock(store, sku, day):
    """Roughly one item in thirteen is out of stock at a store on a given day, but
    never at every store at once, so the buyer always has somewhere to compare."""
    short = {s: jitter(f"stock:{day}:{s}:{sku}") < -0.85 for s in STORES}
    return not short[store] or all(short.values())


def product(store, row, day=None):
    q = quote(store, row, day)
    price = {"amount": q["price_minor"], "currency": "USD"}
    return {
        "id": row["product_id"],
        "title": row["name"],
        "description": {"plain": f"{row['name']} at {STORES[store]['name']}."},
        "url": f"{base_url()}/{store}/catalog/{row['product_id']}",
        "categories": [{"value": row["category"], "taxonomy": "merchant"}] if row["category"] else [],
        "price_range": {"min": price, "max": price},
        "variants": [
            {
                "id": row["product_id"],
                "title": row["name"],
                "price": price,
                "availability": {"available": q["available"]},
            }
        ],
        "store": STORES[store]["name"],
        "mock": True,
    }


QUERY = """SELECT product_id,name,category,unit_cost,
 (SELECT price FROM price_history WHERE product_id=p.product_id ORDER BY id DESC LIMIT 1) AS our_price
 FROM products p WHERE archived_at IS NULL"""


@app.get("/health")
async def health():
    return {"status": "ok", "mock": True, "day": today().isoformat()}


@app.get("/")
async def stores(request: Request):
    if wants_html(request):
        items = "".join(
            f"<li><a href=\"{html.escape(base_url())}/{key}/catalog\">{html.escape(cfg['name'])}</a> "
            f"<span class=\"muted\">{html.escape(cfg['tagline'])}</span></li>"
            for key, cfg in STORES.items()
        )
        return page("Mock competitor stores", f"<h1>Mock competitor stores</h1><div class=\"notice\">{MOCK_NOTICE}</div><ul>{items}</ul>")
    return {
        "mock": True,
        "day": today().isoformat(),
        "stores": [
            {"id": key, "name": cfg["name"], "tagline": cfg["tagline"], "url": f"{base_url()}/{key}"}
            for key, cfg in STORES.items()
        ],
    }


@app.get("/prices")
async def prices(skus: str = ""):
    wanted = [s.strip() for s in skus.split(",") if s.strip()]
    sql = QUERY + (" AND product_id=ANY($1::text[])" if wanted else "")
    rows = await pool.fetch(sql, wanted) if wanted else await pool.fetch(sql)
    day = today()
    return {
        "day": day.isoformat(),
        "prices": {
            row["product_id"]: [
                {
                    "store": key,
                    "name": cfg["name"],
                    "url": f"{base_url()}/{key}/catalog/{row['product_id']}",
                    **quote(key, row, day),
                }
                for key, cfg in STORES.items()
            ]
            for row in rows
        },
    }


def store_or_404(store):
    if store not in STORES:
        raise HTTPException(404, "Unknown store.")
    return STORES[store]


@app.get("/{store}")
async def store_page(store: str, request: Request):
    """Where the store's URL lands: what it is and where its catalogue and
    UCP profile are, so a link from the console or the shopper never dead-ends."""
    cfg = store_or_404(store)
    count = await pool.fetchval("SELECT count(*) FROM products WHERE archived_at IS NULL")
    base = f"{base_url()}/{store}"
    if wants_html(request):
        return page(cfg["name"], f"<h1>{html.escape(cfg['name'])}</h1><p class=\"muted\">{html.escape(cfg['tagline'])}</p>"
                    f"<div class=\"notice\">{MOCK_NOTICE}</div><p>{count} products priced today: "
                    f"<a href=\"{html.escape(base)}/catalog\">see the catalogue</a>.</p>")
    return {
        "id": store,
        "name": cfg["name"],
        "tagline": cfg["tagline"],
        "mock": True,
        "day": today().isoformat(),
        "products": count,
        "catalog": base + "/catalog",
        "ucp_profile": base + "/.well-known/ucp",
        "search": {"method": "POST", "url": base + "/catalog/search", "body": {"query": "milk"}},
    }


@app.get("/{store}/catalog")
async def catalog(store: str, request: Request):
    """Every product the store carries, priced for today."""
    store_or_404(store)
    rows = await pool.fetch(QUERY + " ORDER BY product_id")
    products = [product(store, r) for r in rows]
    if wants_html(request):
        name = STORES[store]["name"]
        lines = "".join(
            f"<tr><td><a href=\"{html.escape(p['url'])}\">{html.escape(p['title'])}</a><br><span class=\"muted\">{p['id']}</span></td>"
            f"<td>{html.escape(p['categories'][0]['value']) if p['categories'] else ''}</td>"
            f"<td class=\"num\">{money(p['variants'][0]['price']['amount'])}</td></tr>"
            for p in products
        )
        return page(f"{name} catalogue", f"<h1>{html.escape(name)}</h1><p class=\"muted\">{len(products)} products, priced {today().isoformat()}.</p>"
                    f"<div class=\"notice\">{MOCK_NOTICE}</div><table><thead><tr><th>Product</th><th>Category</th><th>Price</th></tr></thead>"
                    f"<tbody>{lines}</tbody></table>")
    return {"store": STORES[store]["name"], "mock": True, "day": today().isoformat(), "products": products}


@app.get("/{store}/.well-known/ucp")
async def profile(store: str):
    cfg = store_or_404(store)
    return {
        "ucp": {
            "version": VERSION,
            "services": {"dev.ucp.shopping": [{"version": VERSION, "transport": "rest", "endpoint": f"{base_url()}/{store}"}]},
            "capabilities": {"dev.ucp.shopping.catalog.search": [{"version": VERSION}], "dev.ucp.shopping.catalog.lookup": [{"version": VERSION}]},
            "payment_handlers": {},
        },
        "mock_competitor": {"name": cfg["name"], "tagline": cfg["tagline"], "checkout": "not offered; this store exists for price comparison in the ShelfIQ demo"},
    }


class Search(BaseModel):
    query: str = ""
    pagination: dict = {}


@app.post("/{store}/catalog/search")
async def search(store: str, body: Search):
    store_or_404(store)
    rows = await pool.fetch(QUERY + " AND (name ILIKE $1 OR product_id ILIKE $1 OR category ILIKE $1) ORDER BY product_id LIMIT 50", f"%{body.query}%")
    return {"ucp": {"version": VERSION}, "store": STORES[store]["name"], "mock": True, "products": [product(store, r) for r in rows]}


@app.get("/{store}/catalog/{sku}")
async def lookup(store: str, sku: str, request: Request):
    store_or_404(store)
    row = await pool.fetchrow(QUERY + " AND product_id=$1", sku)
    if not row:
        raise HTTPException(404, "Product not found.")
    p = product(store, row)
    if wants_html(request):
        name = STORES[store]["name"]
        return page(p["title"], f"<p class=\"muted\"><a href=\"{html.escape(base_url())}/{store}/catalog\">{html.escape(name)}</a></p>"
                    f"<h1>{html.escape(p['title'])}</h1><p class=\"muted\">{p['id']}</p>"
                    f"<p style=\"font-size:26px\"><strong>{money(p['variants'][0]['price']['amount'])}</strong> today at {html.escape(name)}</p>"
                    f"<div class=\"notice\">{MOCK_NOTICE}</div>")
    return p
