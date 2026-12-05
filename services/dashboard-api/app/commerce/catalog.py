from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import Field

from .. import cache, db
from .common import Model, VERSION, enabled, minor, rate_limit

# Seconds a storefront read may be served from the cache. Price, stock and
# listing events drop the entries early (bus.emit -> cache.invalidate).
READ_TTL = 5

router = APIRouter(tags=["development-catalog"], dependencies=[Depends(rate_limit)])


class Pagination(Model):
    limit: int = Field(default=24, ge=1, le=100)
    cursor: str | None = None


class Search(Model):
    query: str = Field(default="", max_length=200)
    pagination: Pagination = Field(default_factory=Pagination)


class Lookup(Model):
    ids: list[str] = Field(min_length=1, max_length=100)


def absolute(base, url):
    """Pictures are stored as the path the API serves them at; outside agents
    need a URL they can fetch."""
    return base + url if url.startswith("/") else url


def product(row, base):
    amount = minor(row["online_price"] or row["shelf_price"])
    price = {"amount": amount, "currency": "USD"}
    return {
        "id": row["product_id"],
        "title": row["name"],
        "description": {"plain": row["description"]},
        "url": base + "/shop/p/" + row["product_id"],
        "categories": [{"value": row["category"], "taxonomy": "merchant"}]
        if row["category"]
        else [],
        "price_range": {"min": price, "max": price},
        "media": [{"type": "image", "url": absolute(base, url)} for url in row["images"]],
        "variants": [
            {
                "id": row["product_id"],
                "sku": row["sku"] or row["product_id"],
                "title": row["name"],
                "description": {"plain": row["description"]},
                "price": price,
                "availability": {"available": (row["stock_on_hand"] or 0) > 0},
            }
        ],
    }


QUERY = """SELECT p.*,(SELECT price FROM price_history WHERE product_id=p.product_id ORDER BY id DESC LIMIT 1) AS shelf_price
 FROM products p WHERE online AND archived_at IS NULL"""


@router.get("/api/storefront/profile")
async def discovery(request: Request):
    # Local development binding. No third-party certification, live payment or
    # authenticated platform profile discovery is advertised by this profile.
    base = str(request.base_url).rstrip("/")
    caps = {
        name: [
            {
                "version": VERSION,
                "spec": f"https://ucp.dev/{VERSION}/specification/shopping/{path}",
                "schema": f"https://ucp.dev/{VERSION}/schemas/shopping/{schema}.json",
            }
        ]
        for name, path, schema in [
            ("dev.ucp.shopping.checkout", "checkout", "checkout"),
            ("dev.ucp.shopping.catalog.search", "catalog/search", "catalog_search"),
            ("dev.ucp.shopping.catalog.lookup", "catalog/lookup", "catalog_lookup"),
        ]
    }
    return {
        "ucp": {
            "version": VERSION,
            "services": {
                "dev.ucp.shopping": [
                    {
                        "version": VERSION,
                        "spec": f"https://ucp.dev/{VERSION}/specification/overview",
                        "transport": "rest",
                        "schema": f"https://ucp.dev/{VERSION}/services/shopping/rest.openapi.json",
                        "endpoint": base + "/ucp/v1",
                    }
                ]
            },
            "capabilities": caps,
            "payment_handlers": {},
        },
        "shelfiq_development": {
            "test_payments_only": True,
            "negotiation": "local extension; namespace registration pending",
            "production_ready": False,
            "buyer_auth": "client-generated random bearer token; minimum 32 characters",
            "limitations": [
                "Local checkout payment/fulfillment shapes are development bindings.",
                "Public deployment requires TLS 1.3, platform negotiation and RFC 9421 signing.",
            ],
        },
    }


@router.post("/api/storefront/catalog/search")
async def search(body: Search, request: Request):
    base = str(request.base_url).rstrip("/")
    key = f"storefront:search:{base}:{body.query}:{body.pagination.limit}:{body.pagination.cursor or ''}"
    return await cache.remember(key, READ_TTL, lambda: _search(body, base))


async def _search(body: Search, base: str):
    cursor = body.pagination.cursor or ""
    async with db.pool().acquire() as conn:
        await enabled(conn)
        rows = await conn.fetch(
            QUERY
            + """ AND (name ILIKE $1 OR product_id ILIKE $1) AND product_id>$2
            AND (online_price IS NOT NULL OR EXISTS(SELECT 1 FROM price_history WHERE product_id=p.product_id))
            ORDER BY product_id LIMIT $3""",
            "%" + body.query + "%",
            cursor,
            body.pagination.limit + 1,
        )
    more = len(rows) > body.pagination.limit
    rows = rows[: body.pagination.limit]
    return {
        "ucp": {
            "version": VERSION,
            "capabilities": {"dev.ucp.shopping.catalog.search": [{"version": VERSION}]},
        },
        "products": [product(p, base) for p in rows],
        "pagination": {
            "cursor": rows[-1]["product_id"] if more else None,
            "has_next_page": more,
        },
    }


@router.post("/api/storefront/catalog/lookup")
async def lookup(body: Lookup, request: Request):
    base = str(request.base_url).rstrip("/")
    key = f"storefront:lookup:{base}:{','.join(sorted(body.ids))}"
    return await cache.remember(key, READ_TTL, lambda: _lookup(body, base))


async def _lookup(body: Lookup, base: str):
    async with db.pool().acquire() as conn:
        await enabled(conn)
        rows = await conn.fetch(QUERY + " AND product_id=ANY($1::text[])", body.ids)
    found = [
        product(p, base)
        for p in rows
        if p["online_price"] or p["shelf_price"]
    ]
    return {
        "ucp": {
            "version": VERSION,
            "capabilities": {"dev.ucp.shopping.catalog.lookup": [{"version": VERSION}]},
        },
        "products": found,
        "messages": [
            {"type": "error", "code": "not_found", "content": id, "severity": "recoverable"}
            for id in body.ids
            if id not in {x["id"] for x in found}
        ],
    }


FACTOR_NAMES = {
    "seasonality": "season and events",
    "competitor_price": "competitor prices",
    "demand": "demand forecast",
    "inventory": "stock position",
    "owner_limits": "owner price limits",
    "rounding": "rounding to a 9",
}


@router.get("/api/public/products/{pid}/why")
async def why(pid: str):
    return await cache.remember(f"storefront:why:{pid}", READ_TTL, lambda: _why(pid))


async def _why(pid: str):
    """The public explanation of a price: who approved it, when, and when the price
    came from the agent, the signed contribution of every pricing factor."""
    row = await db.fetchrow(
        """SELECT h.*,p.online_price,p.name,p.images FROM price_history h JOIN products p USING(product_id)
        WHERE product_id=$1 AND p.online AND p.archived_at IS NULL ORDER BY h.id DESC LIMIT 1""",
        pid,
    )
    if not row:
        raise HTTPException(404, "Product not available.")
    out = {
        "product_id": pid,
        "name": row["name"],
        "images": list(row["images"]),
        "price": str(row["online_price"] or row["price"]),
        "changed_at": row["ts"].isoformat(),
        "reason_tag": row["reason_tag"],
        "approval": row["approval"],
        "factors": [],
    }
    decision = None
    if row["decision_id"]:
        decision = await db.fetchrow(
            """SELECT pr.current_price,pr.proposed_price,pr.final_price,pr.rationale,pr.agent_version,s.shap
            FROM proposals pr LEFT JOIN shap_vectors s USING(decision_id) WHERE pr.decision_id=$1""",
            row["decision_id"],
        )
    if row["online_price"]:
        out["sentence"] = "The store set a separate online price."
    elif decision and decision["shap"]:
        factors = sorted(decision["shap"], key=lambda f: -abs(float(f["value"])))
        out["factors"] = [
            {"factor": f["feature"], "label": FACTOR_NAMES.get(f["feature"], f["feature"]), "usd": round(float(f["value"]), 2)}
            for f in factors
        ]
        out["previous_price"] = str(decision["current_price"])
        top = [f for f in out["factors"] if abs(f["usd"]) >= 0.01][:3]
        parts = ", ".join(f"{f['label']} {'+' if f['usd'] > 0 else '-'}${abs(f['usd']):.2f}" for f in top)
        verb = "approved" if row["approval"] == "manager" else "amended" if row["approval"] == "override" else "auto-approved"
        out["sentence"] = (
            f"Moved from ${decision['current_price']} to ${row['price']} on {row['ts'].date().isoformat()}; "
            f"the store {verb} the agent's proposal. Largest factors: {parts}."
        )
    else:
        out["sentence"] = f"The store approved this price with the reason: {row['reason_tag']}."
    return out
