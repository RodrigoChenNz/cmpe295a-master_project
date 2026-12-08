"""Long-running MQTT workers. The API alone writes approvals and price history."""

import asyncio
import contextlib
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import aiomqtt
import asyncpg
import httpx
import numpy as np

from .calendar import season_factor
from .contracts import dumps, loads, validate
from .mqtt import options
from .device import DisplayStore
from .explain import explanation, headline, rationale, reason_tag
from .forecasting import inventory_estimate
from .pricing import RulePolicy

log = logging.getLogger("shelfiq.workers")


def now():
    return datetime.now(timezone.utc)


def touch(role):
    Path(f"/tmp/shelfiq-{role}.health").touch()


async def publish(client, family, p, *, retain=False, qos=1, key=None):
    validate(family, p)
    key = key or p.get("product_id") or p.get("label_id")
    await client.publish(f"retail/{family}/{key}", dumps(p), qos=qos, retain=retain)


async def competitor_prices(http):
    """Lowest available competitor price per SKU from the mock stores, if configured."""
    url = os.getenv("COMPETITORS_URL", "").rstrip("/")
    if not url or http is None:
        return {}
    try:
        response = await http.get(url + "/prices", timeout=5)
        response.raise_for_status()
        quotes = response.json()["prices"]
    except Exception as exc:  # noqa: BLE001 - the simulator must keep running
        log.warning("competitor prices unavailable (%s); using synthetic offsets", exc)
        return {}
    return {
        sku: min(q["price_minor"] for q in offers if q["available"]) / 100
        for sku, offers in quotes.items()
        if any(q["available"] for q in offers)
    }


# Typical units sold per day by category: groceries turn over fast, a TV does not.
BASE_DEMAND = {
    "Dairy": 16,
    "Bakery": 14,
    "Produce": 20,
    "Pantry": 8,
    "Seafood": 5,
    "Electronics": 2,
    "Clothing": 4,
}


async def simulator(client, pool):
    seed = int(os.getenv("SIM_SEED", "42"))
    rng = np.random.default_rng(seed)
    histories = {}
    tick = 0
    http = httpx.AsyncClient()
    while True:
        rows = await pool.fetch("""SELECT p.product_id,p.category,p.unit_cost,p.stock_on_hand,ph.price,(SELECT (commerce_enabled OR inventory_ledger_enabled) FROM store_settings WHERE id) AS commerce_enabled
            FROM products p JOIN LATERAL(SELECT price FROM price_history WHERE product_id=p.product_id ORDER BY id DESC LIMIT 1) ph ON TRUE ORDER BY p.product_id""")
        market = await competitor_prices(http)
        for row in rows:
            cost = float(row["unit_cost"])
            if cost <= 0:
                continue
            sku = row["product_id"]
            base = BASE_DEMAND.get(row["category"], 10)
            history = histories.setdefault(
                sku, list(np.maximum(0, rng.normal(base, 0.2 * base, 28)).round(0))
            )
            season, _ = season_factor(row["category"])
            sold = max(
                0,
                int(
                    round(
                        base * season * (1 + 0.2 * np.sin(tick * 2 * np.pi / 7))
                        + rng.normal(0, 0.15 * base)
                    )
                ),
            )
            stock = max(
                0,
                (row["stock_on_hand"] if row["stock_on_hand"] is not None else 200)
                - sold,
            )
            if row["commerce_enabled"]:
                stock = row["stock_on_hand"] or 0
            elif tick % 7 == 0:
                stock = 200
            history.append(sold)
            history = history[-90:]
            histories[sku] = history
            p = dict(
                product_id=sku,
                state_id=str(uuid4()),
                ts=now().isoformat(),
                unit_cost=cost,
                current_price=float(row["price"]),
                competitor_price=market.get(sku)
                or round(float(row["price"]) * (1 + rng.uniform(-0.03, 0.03)), 2),
                units_on_hand=stock,
                day_of_week=tick % 7,
                time_of_day_bucket=tick % 4,
                sales_history=[float(v) for v in history],
                source="simulator",
            )
            await publish(client, "state", p, retain=True)
        touch("simulator")
        tick += 1
        await asyncio.sleep(float(os.getenv("SIM_INTERVAL", "15")))


async def forecaster(client):
    await client.subscribe("retail/state/+", qos=1)
    method = os.getenv("FORECAST_METHOD", "seasonal")
    async for msg in client.messages:
        try:
            p = validate("state", loads(msg.payload))
            estimate = await asyncio.to_thread(
                inventory_estimate, p["sales_history"], p["units_on_hand"], method
            )
            out = dict(
                product_id=p["product_id"],
                state_id=p["state_id"],
                dead_stock_risk=estimate["risk"],
                forecast_daily=round(estimate["daily_demand"], 4),
                risk_kind="heuristic_score",
                predicted_sellby=(now() + timedelta(days=estimate["days_to_clear"]))
                .date()
                .isoformat(),
                units_on_hand=p["units_on_hand"],
                model_version=f"{method}-v1",
                ts=p["ts"],
            )
            await publish(client, "inventory", out, retain=True, qos=0)
            touch("forecaster")
        except Exception:
            log.exception("Forecast rejected")


async def live_pricing(client, pool=None):
    policy = RulePolicy()
    version = RulePolicy.version
    states = {}
    forecasts = {}
    policies = {}
    processed = {}
    categories = {}

    async def category_of(sku):
        """The product's category, for the headline (perishables spoil)."""
        if pool is None:
            return None
        if sku not in categories:
            categories[sku] = await pool.fetchval(
                "SELECT category FROM products WHERE product_id=$1", sku
            )
        return categories[sku]

    for topic in [
        "retail/state/+",
        "retail/inventory/+",
        "retail/guardrail/+",
        "retail/price/+",
        "retail/decision/+",
    ]:
        await client.subscribe(topic, qos=1)
    async for msg in client.messages:
        try:
            family = str(msg.topic).split("/")[1]
            p = validate(family, loads(msg.payload))
            sku = p["product_id"]
            if family == "state":
                if sku in states and p["ts"] <= states[sku]["ts"]:
                    continue
                states[sku] = p
            elif family == "inventory":
                forecasts[sku] = p
            elif family == "guardrail":
                policies[sku] = p
                continue
            else:
                # Approved prices and all decision outcomes are feedback, not new
                # training samples: realized demand belongs in offline training.
                touch("pricing")
                continue
            state = states.get(sku)
            fc = forecasts.get(sku)
            if (
                not state
                or not fc
                or fc.get("state_id") != state["state_id"]
                or processed.get(sku) == state["state_id"]
            ):
                continue
            age = (
                now() - datetime.fromisoformat(str(state["ts"]).replace("Z", "+00:00"))
            ).total_seconds()
            if not -5 <= age <= 120:
                continue
            if pool and await pool.fetchval(
                """SELECT EXISTS(SELECT 1 FROM agent_price_jobs j JOIN proposals p USING(decision_id)
                WHERE j.product_id=$1 AND p.status='pending')""",
                sku,
            ):
                continue
            cost = float(state["unit_cost"])
            limits = policies.get(sku, {})
            lo = float(limits.get("min_price", cost * 1.05))
            hi = float(limits.get("max_price", cost * 1.9))
            result = policy.propose(
                state,
                cost=cost,
                minimum=lo,
                maximum=hi,
                forecast_daily=fc.get("forecast_daily"),
                dead_stock_risk=fc.get("dead_stock_risk"),
            )
            identifier = str(uuid4())
            timestamp = now()
            proposal = dict(
                product_id=sku,
                decision_id=identifier,
                current_price=float(state["current_price"]),
                proposed_price=float(result.price),
                currency="USD",
                reason_tag=reason_tag(result),
                headline=headline(result, category=await category_of(sku)),
                agent_version=version,
                ts=timestamp.isoformat(),
                # Suggestions do not lapse: a manager reviews them when there is
                # time. The contract still wants an expiry, so it is far away.
                expires_at=(timestamp + timedelta(days=365)).isoformat(),
                rationale=rationale(
                    result, note=f"Demand forecast uses {fc['model_version']}."
                ),
            )
            await publish(client, "proposal", proposal)
            await publish(
                client,
                "explain",
                dict(
                    product_id=sku,
                    decision_id=identifier,
                    ts=timestamp.isoformat(),
                    **explanation(result),
                ),
            )
            processed[sku] = state["state_id"]
            touch("pricing")
        except Exception:
            log.exception("Pricing input rejected")


def emulated_labels():
    """Which labels the emulator stands in for. EMULATE_LABELS is '*' (every paired
    label: the default, for software-only stacks and the tests), a comma-separated
    list of label ids, or empty for none. A stack with real displays attached runs
    it empty: an emulator answering for a physical label would make the console
    report a shelf as online and confirmed when nothing on the shelf changed."""
    raw = os.getenv("EMULATE_LABELS", "*").strip()
    return None if raw == "*" else {x.strip() for x in raw.split(",") if x.strip()}


async def device(client, pool):
    store = DisplayStore(os.getenv("DEVICE_STATE", "artifacts/device.sqlite3"))
    allowed = emulated_labels()
    mine = lambda label_id: allowed is None or label_id in allowed  # noqa: E731
    await client.subscribe("retail/price/+", qos=1)
    log.info("device emulator stands in for %s", "every paired label" if allowed is None else (sorted(allowed) or "no label"))

    async def heartbeats():
        while True:
            rows = await pool.fetch(
                "SELECT label_id,product_id FROM shelf_labels WHERE product_id IS NOT NULL"
            )
            for row in rows:
                if not mine(row["label_id"]):
                    continue
                await publish(
                    client,
                    "shelf",
                    dict(
                        label_id=row["label_id"],
                        product_id=row["product_id"],
                        event="heartbeat",
                        ts=now().isoformat(),
                        firmware="emulator-1.0",
                        emulated=True,
                        rssi=-45,
                        battery=100,
                    ),
                    key=row["label_id"],
                )
            # Re-ack durable state after reconnect; the API verifies current binding,
            # publication and exact content before accepting any confirmation.
            for state in store.all():
                if not mine(state["label_id"]):
                    continue
                state["ts"] = now().isoformat()
                await publish(client, "shelf", state, key=state["label_id"])
            touch("device")
            await asyncio.sleep(10)

    task = asyncio.create_task(heartbeats())
    try:
        async for msg in client.messages:
            try:
                p = validate("price", loads(msg.payload))
                if "publication_id" not in p:
                    continue
                labels = await pool.fetch(
                    "SELECT label_id FROM shelf_labels WHERE product_id=$1",
                    p["product_id"],
                )
                for label in labels:
                    if not mine(label["label_id"]):
                        continue
                    state = store.receive(label["label_id"], p)
                    await publish(client, "shelf", state, key=label["label_id"])
                touch("device")
            except Exception:
                log.exception("Device message rejected")
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        store.conn.close()


async def run(role):
    logging.basicConfig(level=logging.INFO)
    pool = None
    if role in {"simulator", "device", "pricing"}:
        pool = await asyncpg.create_pool(
            os.environ.get(
                "DATABASE_URL",
                "postgresql://retail:retail_dev_only@localhost:5432/retail_pricing",
            ),
            min_size=1,
            max_size=2,
        )
    try:
        while True:
            try:
                async with aiomqtt.Client(
                    hostname=os.getenv("MQTT_HOST", "localhost"),
                    port=int(os.getenv("MQTT_PORT", "1883")),
                    identifier="shelfiq-" + role,
                    **options(),
                ) as client:
                    log.info("%s connected", role)
                    if role == "simulator":
                        await simulator(client, pool)
                    elif role == "device":
                        await device(client, pool)
                    elif role == "forecaster":
                        await forecaster(client)
                    elif role == "pricing":
                        await pricing(client, pool)
                    else:
                        raise ValueError("Unknown worker")
            except (aiomqtt.MqttError, OSError):
                log.exception("%s disconnected; retrying", role)
                await asyncio.sleep(2)
    finally:
        if pool:
            await pool.close()


async def nightly_price_jobs(client, pool):
    version = RulePolicy.version
    while True:
        async with pool.acquire() as conn:
            async with conn.transaction():
                if await conn.fetchval("SELECT pg_try_advisory_xact_lock(2952042)"):
                    jobs = await conn.fetch("""SELECT j.* FROM agent_price_jobs j JOIN agent_runs r USING(run_id)
                        WHERE r.status IN ('queued','running') AND (sent_at IS NULL OR (sent_at<now()-interval '5 seconds'
                        AND (NOT EXISTS(SELECT 1 FROM proposals WHERE decision_id=j.decision_id)
                             OR NOT EXISTS(SELECT 1 FROM shap_vectors WHERE decision_id=j.decision_id))))
                        ORDER BY j.created_at LIMIT 20 FOR UPDATE OF j""")
                    for job in jobs:
                        payload = (
                            json.loads(job["payload"])
                            if isinstance(job["payload"], str)
                            else job["payload"]
                        )
                        state = payload["state"]
                        damping = float(payload.get("feedback_penalty", 0))
                        result = RulePolicy(damping=damping).propose(
                            state,
                            cost=float(state["unit_cost"]),
                            minimum=payload["minimum"],
                            maximum=payload["maximum"],
                            forecast_daily=payload.get("forecast_daily"),
                            dead_stock_risk=payload.get("dead_stock_risk"),
                            season=payload.get("season", 1.0),
                        )
                        did = str(job["decision_id"])
                        if "proposal_ts" not in payload:
                            payload["proposal_ts"] = now().isoformat()
                            await conn.execute(
                                "UPDATE agent_price_jobs SET payload=$2::jsonb WHERE job_id=$1",
                                job["job_id"],
                                json.dumps(payload),
                            )
                        ts = datetime.fromisoformat(payload["proposal_ts"])
                        note = (
                            f"Nightly review; the owner's past verdicts damp the signal rules by {damping:.0%}."
                            if damping
                            else "Nightly review."
                        )
                        proposal = dict(
                            product_id=job["product_id"],
                            decision_id=did,
                            current_price=float(state["current_price"]),
                            proposed_price=float(result.price),
                            currency="USD",
                            reason_tag=reason_tag(result),
                            headline=headline(
                                result,
                                category=payload.get("category"),
                                events=payload.get("season_events"),
                            ),
                            agent_version=version + "-feedback",
                            ts=ts.isoformat(),
                            expires_at=(ts + timedelta(days=365)).isoformat(),  # never lapses
                            rationale=rationale(result, note=note),
                        )
                        await publish(client, "proposal", proposal)
                        await publish(
                            client,
                            "explain",
                            dict(
                                product_id=job["product_id"],
                                decision_id=did,
                                ts=ts.isoformat(),
                                **explanation(result),
                            ),
                        )
                        await conn.execute(
                            "UPDATE agent_price_jobs SET sent_at=now() WHERE job_id=$1",
                            job["job_id"],
                        )
        await asyncio.sleep(1)


async def worker_liveness(pool, role):
    version = RulePolicy.version
    while True:
        await pool.execute(
            "INSERT INTO worker_heartbeats(role,last_seen,model_version) VALUES($1,now(),$2) ON CONFLICT(role) DO UPDATE SET last_seen=now(),model_version=$2",
            role,
            version,
        )
        await asyncio.sleep(5)


def live_proposals_enabled() -> bool:
    """Whether the worker files a suggestion on every simulator tick. Off by default:
    a manager asks for suggestions (Run store review now, or the nightly review) and
    the inbox empties as they decide. LIVE_PROPOSALS=1 restores continuous proposals."""
    return os.getenv("LIVE_PROPOSALS", "0").strip().lower() in ("1", "true", "yes", "on")


async def pricing(client, pool):
    tasks = [
        asyncio.create_task(worker_liveness(pool, "pricing")),
        asyncio.create_task(nightly_price_jobs(client, pool)),
    ]
    if live_proposals_enabled():
        tasks.append(asyncio.create_task(live_pricing(client, pool)))
    else:
        log.info("pricing: suggestions on request only (store review, nightly); LIVE_PROPOSALS=1 for continuous proposals")
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
        for task in done:
            task.result()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
