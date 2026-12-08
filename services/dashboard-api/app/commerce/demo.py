"""One-command demo reset. Puts the store back to the baseline in infra/demo/baseline.json
so the booth can replay the same story any number of times. Worker state
(simulator observations, forecasts) is kept: it is sensor input, not demo state.

Only available when DEMO_MODE is set, and only to managers. It clears commerce
state (orders, offers, decisions, runs, wallets, ledgers), restores every product's
price, stock and listing, and republishes the baseline prices so shelf labels
follow. Simulator history, users, locations and device-backed labels are left alone.
"""

import asyncio
import json
import random
import statistics
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import asyncpg
import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import Field

from .. import bus, db, gate
from ..config import settings
from .common import LOAD_TOKEN, Model, audit
from .operations import Manager, Reader

router = APIRouter(tags=["demo"])

# Everything a visitor or the nightly agent creates. Order matters only for
# readability; TRUNCATE ... CASCADE handles the foreign keys.
COMMERCE_TABLES = [
    "ucp_sessions",
    "offers",
    "order_events",
    "orders",
    "checkout_sessions",
    "supplier_checkouts",
    "purchase_orders",
    "inventory_movements",
    "inventory_opening_balances",
    "ledger_entries",
    "decision_feedback",
    "commerce_decisions",
    "commerce_requests",
    "commerce_rate_limits",
    "commerce_webhook_outbox",
    "commerce_webhook_receipts",
    "commerce_audit",
    "agent_price_jobs",
    "agent_runs",
    "market_observations",
    "wallet_entries",
    "buyer_wallets",
    "scheduled_price_publications",
    "shap_vectors",
    "pending_explanations",
    "proposals",
    "agent_audit_log",
]


def baseline_path() -> Path:
    candidates = [Path("/srv/demo/baseline.json")] + [
        parent / "infra/demo/baseline.json" for parent in Path(__file__).resolve().parents
    ]
    return next((p for p in candidates if p.exists()), candidates[0])


def images_dir() -> Path:
    """The committed product pictures (infra/demo/images, /srv/demo/images in the
    container). The API serves the folder at /static/products."""
    candidates = [Path("/srv/demo/images")] + [
        parent / "infra/demo/images" for parent in Path(__file__).resolve().parents
    ]
    return next((p for p in candidates if p.is_dir()), candidates[0])


PICTURE_TYPES = ("jpg", "jpeg", "png", "webp", "svg")


def picture(pid: str) -> str | None:
    """The served path of a product's picture, or None when nothing is committed
    for it. A photograph (jpg/png/webp) wins over the generated SVG tile. The
    path carries a short hash of the file, so a regenerated picture is a new URL
    and no browser or proxy can keep showing the old one."""
    import hashlib

    folder = images_dir()
    for ext in PICTURE_TYPES:
        path = folder / f"{pid}.{ext}"
        if path.is_file():
            digest = hashlib.sha1(path.read_bytes()).hexdigest()[:8]
            return f"/static/products/{pid}.{ext}?v={digest}"
    return None


# A label no real device stands behind: no device id (not a discovered e-ink
# tag), and never heard from except by the emulator. $1 is the baseline's list.
_PLACEHOLDER = (
    "device_id IS NULL AND (last_seen_at IS NULL OR emulated) AND label_id<>ALL($1)"
)


def baseline() -> dict:
    path = baseline_path()
    if not path.exists():
        raise HTTPException(500, "infra/demo/baseline.json is missing from this build.")
    return json.loads(path.read_text(encoding="utf-8"))


def require_demo_mode():
    if not settings.demo_mode:
        raise HTTPException(
            404, "Demo controls are off. Set DEMO_MODE=true in .env to enable them."
        )


@router.get("/api/demo")
async def demo_status(user: Reader):
    """What the demo controls would do, and when the store was last reset."""
    require_demo_mode()
    base = baseline()
    last = await db.fetchrow(
        "SELECT actor,created_at FROM commerce_audit WHERE event='demo_reset' ORDER BY created_at DESC LIMIT 1"
    )
    return {
        "demo_mode": True,
        "demo_date": settings.shelfiq_demo_date or None,
        "products": len(base["products"]),
        "wallet_minor": base["store"]["demo_wallet_minor"],
        "last_reset": last["created_at"].isoformat() if last else None,
        "last_reset_by": last["actor"] if last else None,
    }


@router.post("/api/demo/reset")
async def reset(user: Manager):
    require_demo_mode()
    for attempt in range(3):
        try:
            return await _reset(user)
        except asyncpg.DeadlockDetectedError:
            # The truncate below meets an ingest worker writing a shelf confirmation
            # and Postgres aborts one side. The reset is idempotent: try again shortly.
            await asyncio.sleep(0.5 * (attempt + 1))
    raise HTTPException(503, "The store was busy; run the reset again.")


async def _reset(user):
    base = baseline()
    started = datetime.now(timezone.utc)
    async with db.pool().acquire() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(2952027)")
        # Lock the catalogue first so a concurrent checkout cannot slip between
        # the truncate and the stock restore.
        await conn.fetch("SELECT product_id FROM products ORDER BY product_id FOR UPDATE")
        await conn.execute(f"TRUNCATE {', '.join(COMMERCE_TABLES)} CASCADE")
        await conn.execute("DELETE FROM price_history")

        supplier_id = await conn.fetchval(
            "SELECT supplier_id FROM suppliers WHERE simulated ORDER BY name LIMIT 1"
        )
        if not supplier_id:
            supplier_id = uuid4()
            await conn.execute(
                "INSERT INTO suppliers(supplier_id,name,simulated,lead_time_days) VALUES($1,$2,true,$3)",
                supplier_id,
                base["supplier"]["name"],
                base["supplier"]["lead_time_days"],
            )
        else:
            await conn.execute(
                "UPDATE suppliers SET lead_time_days=$2 WHERE supplier_id=$1",
                supplier_id,
                base["supplier"]["lead_time_days"],
            )

        store = base["store"]
        await conn.execute(
            """UPDATE store_settings SET commerce_enabled=$1,nightly_enabled=$2,price_delivery_mode=$3,
               shipping_minor=$4,tax_bps=$5,demo_wallet_minor=$6,inventory_ledger_enabled=true WHERE id""",
            store["commerce_enabled"],
            store["nightly_enabled"],
            store["price_delivery_mode"],
            store["shipping_minor"],
            store["tax_bps"],
            store["demo_wallet_minor"],
        )

        # The seed's "sample data" banner describes the design prototype's data;
        # from the first reset on, every figure is the demo baseline and live state.
        if await conn.fetchval("SELECT to_regclass('public.sample_data_marker') IS NOT NULL"):
            await conn.execute("DELETE FROM sample_data_marker")

        # Shelf labels: only ones a real device stands behind are kept. An e-ink
        # tag found by discovery carries a device id; an LCD has reported from
        # its board (heard from, and not by the emulator). Every other label is
        # a placeholder and is removed. Any labels the baseline lists are
        # (re)paired and keep whatever state the device last reported.
        labels = base.get("labels", {})
        keep = list(labels)
        await conn.execute("DELETE FROM label_pushes")  # they point at the price history just deleted
        await conn.execute(
            f"DELETE FROM label_events WHERE label_id IN (SELECT label_id FROM shelf_labels WHERE {_PLACEHOLDER})",
            keep,
        )
        removed = await conn.fetchval(
            f"WITH gone AS (DELETE FROM shelf_labels WHERE {_PLACEHOLDER} RETURNING 1) SELECT count(*) FROM gone",
            keep,
        )
        for label_id, spec in labels.items():
            # A label whose last report came from the emulator carries readings no
            # device ever sent (firmware "emulator-1.0", a signal, a battery): back
            # to "never heard from". What a real board reported stays.
            await conn.execute(
                """INSERT INTO shelf_labels(label_id,kind,product_id,slot_code,status,paired_at)
                   VALUES($1,$2,$3,$4,'offline',now())
                   ON CONFLICT(label_id) DO UPDATE SET kind=EXCLUDED.kind,product_id=EXCLUDED.product_id,
                       slot_code=COALESCE(EXCLUDED.slot_code,shelf_labels.slot_code),
                       paired_at=COALESCE(shelf_labels.paired_at,now()),
                       status=CASE WHEN shelf_labels.emulated THEN 'offline' ELSE shelf_labels.status END,
                       last_seen_at=CASE WHEN shelf_labels.emulated THEN NULL ELSE shelf_labels.last_seen_at END,
                       firmware=CASE WHEN shelf_labels.emulated THEN NULL ELSE shelf_labels.firmware END,
                       rssi_dbm=CASE WHEN shelf_labels.emulated THEN NULL ELSE shelf_labels.rssi_dbm END,
                       battery_pct=CASE WHEN shelf_labels.emulated THEN NULL ELSE shelf_labels.battery_pct END,
                       rendered_line1=CASE WHEN shelf_labels.emulated THEN NULL ELSE shelf_labels.rendered_line1 END,
                       rendered_line2=CASE WHEN shelf_labels.emulated THEN NULL ELSE shelf_labels.rendered_line2 END,
                       emulated=FALSE""",
                label_id,
                spec["kind"],
                spec["product_id"],
                spec.get("slot_code"),
            )

        restored = 0
        for pid, spec in base["products"].items():
            row = await conn.fetchrow("SELECT * FROM products WHERE product_id=$1", pid)
            if not row or row["archived_at"]:
                continue
            image = picture(pid)
            await conn.execute(
                """UPDATE products SET stock_on_hand=$2,online=true,description=$3,online_price=NULL,
                   images=$5,image_url=$6,supplier_id=$4,auto_approve_pct=$7 WHERE product_id=$1""",
                pid,
                spec["stock"],
                spec["description"],
                supplier_id,
                [image] if image else [],
                image,
                # "Always ask" unless the baseline delegates: at the booth, no price
                # reaches a shelf without a person approving it.
                spec.get("auto_approve_pct", store.get("auto_approve_pct")),
            )
            await conn.execute(
                """INSERT INTO supplier_items(supplier_id,product_id,title,unit_cost) VALUES($1,$2,$3,$4)
                   ON CONFLICT (supplier_id,product_id) DO UPDATE SET unit_cost=EXCLUDED.unit_cost""",
                supplier_id,
                pid,
                row["name"],
                row["unit_cost"],
            )
            await conn.execute(
                "INSERT INTO inventory_opening_balances(product_id,quantity) VALUES($1,$2)",
                pid,
                spec["stock"],
            )
            # Republishing through the gate writes price history and queues the
            # retained MQTT price, so labels and the storefront agree again.
            await gate.publish_price(
                product_id=pid,
                price=Decimal(spec["price"]),
                reason_tag="Demo baseline",
                approval="manager",
                approved_by=user.username,
                decision_id=None,
                agent_version=None,
                connection=conn,
            )
            restored += 1

        await audit(
            conn, "demo_reset", "store", user.username,
            {"products": restored, "cleared": COMMERCE_TABLES, "labels": keep, "placeholder_labels_removed": removed},
        )

    for event in ("products", "settings", "decision", "order", "run", "inventory", "market", "price", "labels"):
        bus.emit(event, reset=True)
    # The baseline relinks the LCDs to their products: tell the boards.
    await gate.publish_display_map()
    return {
        "reset_at": started.isoformat(),
        "products": restored,
        "cleared": COMMERCE_TABLES,
        "labels": keep,
        "placeholder_labels_removed": removed,
        "wallet_minor": store["demo_wallet_minor"],
    }


@router.get("/api/demo/platform")
async def platform(user: Reader):
    """What the platform is doing right now: cache backend, ingest pool, outbox."""
    from .. import bus, cache

    pool = bus.ingest_pool
    return {
        "demo_mode": settings.demo_mode,
        "cache": cache.backend(),
        "ingest": {
            "workers": pool.size,
            "queued": pool.depth,
            "handled": pool.handled,
            "failed": pool.failed,
            "busy_seconds": round(pool.busy_seconds, 1),
        },
        "outbox_pending": await db.fetchval("SELECT count(*) FROM message_outbox WHERE sent_at IS NULL"),
        "broker_connected": bool(bus.broker_state().get("connected")),
        "metrics_path": "/metrics",
        "grafana_url": "http://localhost:3000/d/shelfiq-platform",
    }


class Load(Model):
    requests: int = Field(default=300, ge=10, le=5000, strict=True)
    concurrency: int = Field(default=25, ge=1, le=200, strict=True)
    messages: int = Field(default=200, ge=0, le=5000, strict=True)


QUERIES = ["milk", "tv", "coffee", "shirt", "eggs", "", "SKU-01", "jeans", "butter", "speaker"]


@router.post("/api/demo/load")
async def load(body: Load, user: Manager, request: Request):
    """A burst against the storefront and the MQTT ingest path, generated inside
    this process. Good enough to show the cache, the worker pool and the
    dashboards moving at the booth; not a substitute for an external load tool."""
    require_demo_mode()
    base = str(request.base_url).rstrip("/")
    latencies: list[float] = []
    statuses: dict[str, int] = {}
    semaphore = asyncio.Semaphore(body.concurrency)

    async with httpx.AsyncClient(base_url=base, timeout=30, headers={"X-ShelfIQ-Load": LOAD_TOKEN}) as client:

        async def one(i: int):
            async with semaphore:
                started = time.perf_counter()
                try:
                    if i % 5 == 4:
                        r = await client.get(f"/api/public/products/SKU-{random.randint(1, 26):03d}/why")
                    else:
                        r = await client.post(
                            "/api/storefront/catalog/search",
                            json={"query": random.choice(QUERIES), "pagination": {"limit": 24}},
                        )
                    statuses[str(r.status_code)] = statuses.get(str(r.status_code), 0) + 1
                except Exception as exc:  # noqa: BLE001
                    statuses[type(exc).__name__] = statuses.get(type(exc).__name__, 0) + 1
                latencies.append(time.perf_counter() - started)

        http_started = time.perf_counter()
        await asyncio.gather(*(one(i) for i in range(body.requests)))
        http_elapsed = time.perf_counter() - http_started

    # MQTT ingest: synthetic state messages for real products, through the same
    # keyed pool the broker feeds, so per-product ordering and parallelism are
    # exercised exactly as in production.
    from .. import bus

    products = await db.fetch(
        """SELECT p.product_id,p.unit_cost,(SELECT price FROM price_history WHERE product_id=p.product_id ORDER BY id DESC LIMIT 1) AS price
           FROM products p WHERE archived_at IS NULL ORDER BY product_id"""
    )
    ingest = {"messages": 0, "seconds": 0.0, "peak_queue": 0, "per_second": 0.0}
    if body.messages and products:
        pool = bus.ingest_pool
        handled_before, failed_before = pool.handled, pool.failed
        started = time.perf_counter()
        peak = 0
        for i in range(body.messages):
            row = products[i % len(products)]
            price = float(row["price"] or row["unit_cost"] * 1.5)
            payload = {
                "product_id": row["product_id"],
                "state_id": str(uuid4()),
                "ts": datetime.now(timezone.utc).isoformat(),
                "unit_cost": float(row["unit_cost"]),
                "current_price": price,
                "competitor_price": round(price * random.uniform(0.95, 1.05), 2),
                "units_on_hand": random.randint(0, 200),
                "day_of_week": datetime.now(timezone.utc).weekday(),
                "time_of_day_bucket": random.randint(0, 3),
                "sales_history": [float(random.randint(0, 30)) for _ in range(28)],
                "source": "simulator",
            }
            await pool.submit(f"retail/state/{row['product_id']}", json.dumps(payload).encode())
            peak = max(peak, pool.depth)
        while pool.depth and time.perf_counter() - started < 120:
            peak = max(peak, pool.depth)
            await asyncio.sleep(0.05)
        elapsed = time.perf_counter() - started
        ingest = {
            "messages": body.messages,
            "handled": pool.handled - handled_before,
            "failed": pool.failed - failed_before,
            "seconds": round(elapsed, 2),
            "peak_queue": peak,
            "per_second": round(body.messages / elapsed, 1) if elapsed else None,
            "workers": pool.size,
        }

    latencies.sort()

    def pct(q):
        return round(latencies[min(len(latencies) - 1, int(q * len(latencies)))] * 1000, 1) if latencies else None

    from .. import cache

    return {
        "http": {
            "requests": body.requests,
            "concurrency": body.concurrency,
            "seconds": round(http_elapsed, 2),
            "per_second": round(body.requests / http_elapsed, 1) if http_elapsed else None,
            "p50_ms": pct(0.5),
            "p95_ms": pct(0.95),
            "max_ms": round(latencies[-1] * 1000, 1) if latencies else None,
            "mean_ms": round(statistics.mean(latencies) * 1000, 1) if latencies else None,
            "statuses": statuses,
            "cache": cache.backend(),
        },
        "ingest": ingest,
        "note": "Generated inside the API process on the same machine; it shows the cache, worker pool and dashboards under a burst, not the platform's absolute limits.",
    }
