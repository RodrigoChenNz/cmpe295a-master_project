"""One-command demo reset. Puts the store back to the baseline in infra/demo/baseline.json
so the booth can replay the same story any number of times. Worker state
(simulator observations, forecasts) is kept: it is sensor input, not demo state.

Only available when DEMO_MODE is set, and only to managers. It clears commerce
state (orders, offers, decisions, runs, wallets, ledgers), restores every product's
price, stock and listing, and republishes the baseline prices so shelf labels
follow. Simulator history, users, labels and locations are left alone.
"""

import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, HTTPException

from .. import bus, db, gate
from ..config import settings
from .common import audit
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

        restored = 0
        for pid, spec in base["products"].items():
            row = await conn.fetchrow("SELECT * FROM products WHERE product_id=$1", pid)
            if not row or row["archived_at"]:
                continue
            await conn.execute(
                """UPDATE products SET stock_on_hand=$2,online=true,description=$3,online_price=NULL,
                   images='{}',supplier_id=$4 WHERE product_id=$1""",
                pid,
                spec["stock"],
                spec["description"],
                supplier_id,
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
            conn, "demo_reset", "store", user.username, {"products": restored, "cleared": COMMERCE_TABLES}
        )

    for event in ("products", "settings", "decision", "order", "run", "inventory", "market", "price"):
        bus.emit(event, reset=True)
    return {
        "reset_at": started.isoformat(),
        "products": restored,
        "cleared": COMMERCE_TABLES,
        "wallet_minor": store["demo_wallet_minor"],
    }
