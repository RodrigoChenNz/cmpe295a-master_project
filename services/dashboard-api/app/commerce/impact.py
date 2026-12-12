"""Net financial impact of the agent's decisions, for the owner and the booth.

Three honest buckets, each with its basis stated in the response:

* margin_gained: price changes the owner approved, valued at the price delta
  times the forecast units over the week that follows. Observed 24-hour
  outcomes, where the nightly run has recorded them, are reported alongside.
* procurement: purchase orders approved on the agent's advice, with the gross
  profit those units protect at the current shelf price.
* passed_to_customers: markdowns the owner approved (same forecast basis) and
  the discount bulk deals gave buyers on completed orders.

Everything here is a demo estimate on simulated sales; nothing claims causality.
"""

from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter

from .. import db
from .common import wire
from .operations import Reader

router = APIRouter(tags=["commerce-impact"])

HORIZON_DAYS = 7


def d(value) -> Decimal:
    return Decimal(str(value or 0))


@router.get("/api/impact")
async def impact(user: Reader, days: int = 30):
    since = date.today() - timedelta(days=max(1, min(days, 365)))
    async with db.pool().acquire() as conn:
        prices = await conn.fetch(
            """SELECT p.product_id,pr.name,p.current_price,coalesce(p.final_price,p.proposed_price) AS final_price,
               p.status,p.decided_at,p.reason_tag,
               j.payload->'state'->'sales_history' AS history,
               f.outcome
               FROM proposals p JOIN products pr USING(product_id)
               LEFT JOIN agent_price_jobs j USING(decision_id)
               LEFT JOIN decision_feedback f USING(decision_id)
               WHERE p.status IN ('approved','auto_approved','overridden') AND p.decided_at>=$1
               ORDER BY p.decided_at""",
            since,
        )
        orders = await conn.fetch(
            """SELECT c.decision_id,c.status,c.verdict,c.created_at,o.payload AS offer,s.status AS checkout_status,
               s.payload AS checkout
               FROM commerce_decisions c JOIN offers o ON o.decision_id=c.decision_id
               JOIN checkout_sessions s ON s.checkout_id=o.checkout_id
               WHERE c.kind='deal' AND o.status='accepted' AND s.status='completed' AND c.created_at>=$1""",
            since,
        )
        purchases = await conn.fetch(
            """SELECT po.po_id,po.status,po.lines,po.created_at,c.status AS decision_status
               FROM purchase_orders po LEFT JOIN commerce_decisions c ON c.decision_id=po.decision_id
               WHERE po.created_at>=$1 AND po.status<>'canceled'""",
            since,
        )
        shelf = {
            r["product_id"]: (d(r["price"]), d(r["unit_cost"]))
            for r in await conn.fetch(
                """SELECT p.product_id,p.unit_cost,(SELECT price FROM price_history h WHERE h.product_id=p.product_id ORDER BY id DESC LIMIT 1) AS price
                   FROM products p WHERE archived_at IS NULL"""
            )
        }
        sales = await conn.fetchrow(
            """SELECT coalesce(sum(amount) FILTER(WHERE type IN ('sale','refund') AND account='merchandise'),0) AS revenue,
               coalesce(sum(cogs) FILTER(WHERE type IN ('sale','refund') AND account='merchandise'),0) AS cogs,
               coalesce(sum(units) FILTER(WHERE type IN ('sale','refund') AND account='merchandise'),0) AS units,
               count(DISTINCT order_id) FILTER(WHERE type='sale' AND account='merchandise') AS orders
               FROM ledger_entries WHERE created_at>=$1""",
            since,
        )

    series: dict[str, dict[str, Decimal]] = {}

    def bump(day, key, amount):
        row = series.setdefault(day.isoformat(), {"margin": Decimal(0), "customers": Decimal(0), "procurement": Decimal(0)})
        row[key] += amount

    markups = markdowns = Decimal(0)
    observed_profit = Decimal(0)
    observed = 0
    decisions = []
    for r in prices:
        delta = d(r["final_price"]) - d(r["current_price"])
        # Demand basis: the mean of the last week of observed daily sales in the
        # state the agent priced from (the job payload keeps that snapshot).
        history = [float(x) for x in (r["history"] or [])][-7:]
        daily = Decimal(str(round(sum(history) / len(history), 3))) if history else Decimal(0)
        units = daily * HORIZON_DAYS
        value = (delta * units).quantize(Decimal("0.01"))
        if value > 0:
            markups += value
            bump(r["decided_at"].date(), "margin", value)
        elif value < 0:
            markdowns += -value
            bump(r["decided_at"].date(), "customers", -value)
        outcome = (r["outcome"] or {}).get("metrics") if r["outcome"] else None
        if outcome:
            observed += 1
            observed_profit += d(outcome.get("gross_profit"))
        decisions.append(
            {
                "product_id": r["product_id"],
                "name": r["name"],
                "from": str(r["current_price"]),
                "to": str(r["final_price"]),
                "status": r["status"],
                "reason_tag": r["reason_tag"],
                "decided_at": r["decided_at"],
                "forecast_daily": float(daily),
                "estimated_value": str(value),
                "observed": outcome,
            }
        )

    deal_discount = Decimal(0)
    deals = []
    for r in orders:
        offer = r["offer"]
        lists = offer.get("list_prices") or {}
        selected = (offer.get("counter") or {}).get("line_items") or offer["line_items"]
        saved = 0
        for line in selected:
            listed = lists.get(line["id"])
            if listed is None:
                continue
            saved += (int(listed) - int(line["unit_price"]["amount"])) * int(line["quantity"])
        amount = (Decimal(saved) / 100).quantize(Decimal("0.01"))
        deal_discount += amount
        bump(r["created_at"].date(), "customers", amount)
        deals.append(
            {
                "decision_id": str(r["decision_id"]),
                "decided_by": offer.get("decided_by"),
                "units": sum(int(x["quantity"]) for x in selected),
                "discount": str(amount),
                "at": r["created_at"],
            }
        )

    po_total = protected = Decimal(0)
    po_units = 0
    pos = []
    for r in purchases:
        cost = sum(d(x["unit_cost"]) * int(x["quantity"]) for x in r["lines"])
        units = sum(int(x["quantity"]) for x in r["lines"])
        margin = sum(
            max(Decimal(0), shelf.get(x["product_id"], (Decimal(0), Decimal(0)))[0] - d(x["unit_cost"])) * int(x["quantity"])
            for x in r["lines"]
        )
        po_total += cost
        po_units += units
        protected += margin
        bump(r["created_at"].date(), "procurement", margin.quantize(Decimal("0.01")))
        pos.append(
            {
                "po_id": str(r["po_id"]),
                "status": r["status"],
                "units": units,
                "cost": str(cost.quantize(Decimal("0.01"))),
                "gross_profit_protected": str(margin.quantize(Decimal("0.01"))),
                "at": r["created_at"],
            }
        )

    passed = markdowns + deal_discount
    net = markups + protected - passed
    return wire(
        {
            "since": since,
            "horizon_days": HORIZON_DAYS,
            "margin_gained": {
                "estimated": markups,
                "decisions": sum(1 for x in decisions if Decimal(x["estimated_value"]) > 0),
                "observed_decisions": observed,
                "observed_gross_profit_24h": observed_profit,
                "basis": f"Approved price increases x recent daily sales over {HORIZON_DAYS} days; observed figures are 24-hour sales after approval, not causal.",
            },
            "procurement": {
                "purchase_orders": len(pos),
                "units": po_units,
                "committed": po_total,
                "gross_profit_protected": protected,
                "basis": "Units ordered on the agent's advice x (shelf price - unit cost). Supplier payments are simulated.",
            },
            "passed_to_customers": {
                "markdowns": markdowns,
                "deal_discounts": deal_discount,
                "deals": len(deals),
                "total": passed,
                "basis": f"Approved markdowns x recent daily sales over {HORIZON_DAYS} days, plus list-minus-deal price on completed bulk orders.",
            },
            "net": net,
            "sales": {
                "revenue": d(sales["revenue"]),
                "gross_profit": d(sales["revenue"]) - d(sales["cogs"]),
                "units": sales["units"],
                "orders": sales["orders"],
            },
            "series": [{"day": k, **v} for k, v in sorted(series.items())],
            "decisions": decisions[-50:],
            "deals": deals[-50:],
            "purchase_orders": pos[-50:],
        }
    )
