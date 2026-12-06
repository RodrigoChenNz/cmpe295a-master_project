import asyncio
from decimal import Decimal
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from app import ingest, decisions, outbox, bus
from retail.contracts import dumps
from retail.device import render_lines


def proposal(**changes):
    now = datetime.now(timezone.utc)
    return (
        dict(
            product_id="SKU-001",
            decision_id=str(uuid4()),
            current_price=10.4,
            proposed_price=11.4,
            currency="USD",
            reason_tag="Inventory high",
            agent_version="test",
            ts=now.isoformat(),
            expires_at=(now + timedelta(minutes=5)).isoformat(),
        )
        | changes
    )


async def submit(p):
    assert await ingest.handle("retail/proposal/SKU-001", dumps(p))


async def test_redelivery_does_not_supersede_itself(database):
    p = proposal()
    await submit(p)
    await submit(p)
    assert (
        await database.fetchval(
            "SELECT status FROM proposals WHERE decision_id=$1", p["decision_id"]
        )
        == "pending"
    )
    assert (
        await database.fetchval(
            "SELECT count(*) FROM agent_audit_log WHERE event_type='proposal_received'"
        )
        == 1
    )


async def test_old_expiry_never_lapses_but_a_stale_price_cannot_publish(database):
    """Suggestions wait for the manager: an expiry in the past means nothing.
    What still blocks publishing is a proposal whose current price is stale."""
    now = datetime.now(timezone.utc)
    old = proposal(
        ts=(now - timedelta(minutes=10)).isoformat(),
        expires_at=(now - timedelta(minutes=1)).isoformat(),
    )
    await submit(old)
    assert (
        await database.fetchval(
            "SELECT status FROM proposals WHERE decision_id=$1", old["decision_id"]
        )
        == "pending"
    )
    p = proposal(current_price=9.9, proposed_price=10)
    await submit(p)
    with pytest.raises(HTTPException):
        await decisions.decide(p["decision_id"], actor="manager")
    assert await database.fetchval("SELECT count(*) FROM price_history") == 1


async def test_explanation_before_proposal_is_persisted(database):
    p = proposal()
    e = dict(
        product_id="SKU-001",
        decision_id=p["decision_id"],
        base_value=10.4,
        shap=[{"feature": "inventory_level", "value": 1}],
        ts=p["ts"],
    )
    assert await ingest.handle("retail/explain/SKU-001", dumps(e))
    await submit(p)
    assert await database.fetchval("SELECT count(*) FROM shap_vectors") == 1
    assert await database.fetchval("SELECT count(*) FROM pending_explanations") == 0


async def test_nonadditive_and_cross_product_explanations_rejected(database):
    p = proposal()
    await submit(p)
    e = dict(
        product_id="SKU-001",
        decision_id=p["decision_id"],
        base_value=1,
        shap=[{"feature": "inventory_level", "value": 1}],
        ts=p["ts"],
    )
    assert not await ingest.handle("retail/explain/SKU-001", dumps(e))
    assert await database.fetchval("SELECT count(*) FROM shap_vectors") == 0


async def test_concurrent_approvals_have_one_price_and_durable_job(database):
    p = proposal()
    await submit(p)
    results = await asyncio.gather(
        decisions.decide(p["decision_id"], actor="manager-a"),
        decisions.decide(p["decision_id"], actor="manager-b"),
        return_exceptions=True,
    )
    assert sum(isinstance(r, HTTPException) for r in results) == 1
    assert (
        await database.fetchval(
            "SELECT count(*) FROM price_history WHERE decision_id=$1", p["decision_id"]
        )
        == 1
    )
    assert (
        await database.fetchval(
            "SELECT count(*) FROM message_outbox WHERE topic='retail/price/SKU-001'"
        )
        == 1
    )
    assert (
        await database.fetchval(
            "SELECT count(*) FROM message_outbox WHERE sent_at IS NULL"
        )
        >= 1
    )


async def test_publication_failure_rolls_back_entire_decision(database, monkeypatch):
    p = proposal()
    await submit(p)

    async def fail(*args, **kwargs):
        raise RuntimeError("injected outbox failure")

    monkeypatch.setattr(outbox, "enqueue", fail)
    with pytest.raises(RuntimeError):
        await decisions.decide(p["decision_id"], actor="manager")
    assert (
        await database.fetchval(
            "SELECT status FROM proposals WHERE decision_id=$1", p["decision_id"]
        )
        == "pending"
    )
    assert await database.fetchval("SELECT count(*) FROM price_history") == 1


async def test_ack_requires_exact_current_publication(database):
    p = proposal()
    await submit(p)
    result = await decisions.decide(p["decision_id"], actor="manager")
    line1, line2 = render_lines("MILK", 11.4, "Inventory high")
    ack = dict(
        label_id="SHLF-001",
        product_id="SKU-001",
        event="rendered",
        publication_id=result["history_id"],
        price=11.4,
        line1=line1,
        line2=line2,
        rendered_at=datetime.now(timezone.utc).isoformat(),
        ts=datetime.now(timezone.utc).isoformat(),
        firmware="test",
        emulated=True,
    )
    assert not await ingest.handle(
        "retail/shelf/SHLF-001", dumps(ack | {"price": 9.99})
    )
    assert await ingest.handle("retail/shelf/SHLF-001", dumps(ack))
    assert (
        await database.fetchval(
            "SELECT result FROM label_pushes WHERE publication_id=$1",
            result["history_id"],
        )
        == "confirmed"
    )
    assert (
        await database.fetchval(
            "SELECT status FROM shelf_labels WHERE label_id='SHLF-001'"
        )
        == "online"
    )


async def test_outbox_retry_preserves_jobs(database, monkeypatch):
    p = proposal()
    await submit(p)
    await decisions.decide(p["decision_id"], actor="manager")
    monkeypatch.setitem(bus._broker_state, "connected", True)

    async def fail(*args, **kwargs):
        return False

    monkeypatch.setattr(bus, "send_now", fail)
    assert await outbox.drain() == 0
    assert (
        await database.fetchval(
            "SELECT count(*) FROM message_outbox WHERE sent_at IS NULL"
        )
        == 2
    )
    sent = []

    async def success(topic, payload, **kwargs):
        sent.append(topic)
        return True

    monkeypatch.setattr(bus, "send_now", success)
    assert await outbox.drain() == 2
    assert sent[0] == "retail/price/SKU-001"
    assert (
        await database.fetchval(
            "SELECT count(*) FROM message_outbox WHERE sent_at IS NULL"
        )
        == 0
    )


async def test_schema_rejects_malformed_money_and_identity(database):
    assert not await ingest.handle(
        "retail/proposal/SKU-001", dumps(proposal(proposed_price=11.123))
    )
    assert not await ingest.handle("retail/proposal/SKU-002", dumps(proposal()))
    assert await database.fetchval("SELECT count(*) FROM proposals") == 0


async def test_http_auth_decision_and_rbac(database):
    from app.main import app

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        assert (await client.get("/api/products")).status_code == 401
        response = await client.post(
            "/api/auth/setup",
            json=dict(
                username="tester",
                email="tester@example.com",
                full_name="Test Manager",
                password="test-password-123",
            ),
        )
        assert response.status_code == 201, response.text
        await client.post("/api/auth/signout")
        response = await client.post(
            "/api/auth/signin",
            json={"login": "tester@example.com", "password": "test-password-123"},
        )
        assert response.status_code == 200, response.text
        p = proposal()
        await submit(p)
        response = await client.post(
            f"/api/suggestions/{p['decision_id']}/approve", json={}
        )
        assert response.status_code == 200, response.text
        assert response.json()["published"] is False
        assert (
            await database.fetchval(
                "SELECT approved_by FROM price_history WHERE decision_id=$1",
                p["decision_id"],
            )
            == "tester"
        )
        await database.execute("UPDATE users SET role='viewer' WHERE username='tester'")
        response = await client.post(
            "/api/suggestions/" + p["decision_id"] + "/approve", json={}
        )
        assert response.status_code == 403


async def test_late_old_proposal_cannot_replace_newer_work(database):
    newest = proposal()
    await submit(newest)
    old = proposal(ts=(datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat())
    await submit(old)
    assert (
        await database.fetchval(
            "SELECT status FROM proposals WHERE decision_id=$1", newest["decision_id"]
        )
        == "pending"
    )
    assert (
        await database.fetchval(
            "SELECT status FROM proposals WHERE decision_id=$1", old["decision_id"]
        )
        == "superseded"
    )


async def test_identical_live_proposal_keeps_the_pending_card(database):
    """The live worker re-proposes every few seconds; when the numbers and the reason
    have not changed, the pending card keeps its id (so Approve still lands) and
    lives on; a genuinely different proposal still supersedes it."""
    first = proposal()
    await submit(first)
    twin = proposal(expires_at=(datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat())
    await submit(twin)
    status = "SELECT status FROM proposals WHERE decision_id=$1"
    assert await database.fetchval(status, first["decision_id"]) == "pending"
    assert await database.fetchval(status, twin["decision_id"]) == "superseded"
    assert await database.fetchval(
        "SELECT detail->>'duplicate_of' FROM agent_audit_log WHERE decision_id=$1 AND event_type='proposal_received'",
        twin["decision_id"],
    ) == first["decision_id"]
    changed = proposal(proposed_price=11.9)
    await submit(changed)
    assert await database.fetchval(status, first["decision_id"]) == "superseded"
    assert await database.fetchval(status, changed["decision_id"]) == "pending"
    assert (await decisions.decide(changed["decision_id"], actor="manager"))["status"] == "approved"


async def test_unchanged_price_is_filed_as_a_hold_not_a_decision(database):
    """proposed == current: the agent chose not to move. Recorded for the run and
    the audit trail, never pending, so it is not in the inbox and does not count
    in the bell; a real change for the same product still becomes a card."""
    hold = proposal(proposed_price=10.4)
    await submit(hold)
    assert await database.fetchval(
        "SELECT status FROM proposals WHERE decision_id=$1", hold["decision_id"]
    ) == "hold"
    assert await database.fetchval("SELECT count(*) FROM proposals WHERE status='pending'") == 0
    with pytest.raises(HTTPException) as err:
        await decisions.decide(hold["decision_id"], actor="manager")
    assert err.value.status_code == 409
    change = proposal()
    await submit(change)
    assert await database.fetchval(
        "SELECT status FROM proposals WHERE decision_id=$1", change["decision_id"]
    ) == "pending"


async def test_approve_all_takes_every_pending_card_through_the_gate(database):
    from app.commerce.decisions import Bulk, approve_all
    from types import SimpleNamespace

    first = proposal()
    await submit(first)
    # A change big enough to need a human (the fixture's auto-approve band is
    # narrow); it supersedes `first`, so only `other` is pending now.
    other = proposal(proposed_price=11.9)
    await submit(other)
    result = await approve_all(Bulk(tags=["agree"]), SimpleNamespace(username="manager"))
    assert result["count"] == 1 and result["approved"] == ["SKU-001"] and result["skipped"] == []
    assert await database.fetchval(
        "SELECT status FROM proposals WHERE decision_id=$1", other["decision_id"]
    ) == "approved"
    assert await database.fetchval("SELECT count(*) FROM proposals WHERE status='pending'") == 0


async def test_a_suggestion_waits_as_long_as_the_manager_needs(database):
    """Neither housekeeping nor approval looks at expires_at any more."""
    p = proposal(headline="Demand spike, price up")
    await submit(p)
    await database.execute(
        "UPDATE proposals SET expires_at=now()-interval '1 day' WHERE decision_id=$1",
        p["decision_id"],
    )
    assert await ingest.expire_lapsed() == 0
    assert await database.fetchval(
        "SELECT status FROM proposals WHERE decision_id=$1", p["decision_id"]
    ) == "pending"
    assert await database.fetchval(
        "SELECT headline FROM proposals WHERE decision_id=$1", p["decision_id"]
    ) == "Demand spike, price up"
    result = await decisions.decide(p["decision_id"], actor="manager")
    assert result["status"] == "approved"
    assert await database.fetchval("SELECT count(*) FROM price_history") == 2


async def test_manual_override_and_rejection_keep_distinct_audit(database):
    p = proposal()
    await submit(p)
    r = await decisions.decide(
        p["decision_id"], actor="manager", price=Decimal("11.20")
    )
    assert r["status"] == "overridden"
    assert await database.fetchval(
        "SELECT proposed_price FROM proposals WHERE decision_id=$1", p["decision_id"]
    ) == Decimal("11.40")
    assert (
        await database.fetchval(
            "SELECT reason_tag FROM price_history WHERE decision_id=$1",
            p["decision_id"],
        )
        == "Manager override"
    )
    second = proposal(current_price=11.2, proposed_price=12.2)
    await submit(second)
    await decisions.decide(
        second["decision_id"], actor="manager", action="reject", reason="Keep stable"
    )
    assert (
        await database.fetchval(
            "SELECT count(*) FROM price_history WHERE decision_id=$1",
            second["decision_id"],
        )
        == 0
    )


async def test_queued_unsent_push_does_not_timeout(database):
    p = proposal()
    await submit(p)
    await decisions.decide(p["decision_id"], actor="manager")
    await database.execute(
        "UPDATE label_pushes SET published_at=now()-interval '1 hour'"
    )
    assert await ingest.settle_label_pushes() == 0
    assert (
        await database.fetchval("SELECT result FROM label_pushes LIMIT 1") == "pending"
    )


async def test_tls_store_input_records_and_queues_atomically(database, monkeypatch):
    from app.config import settings
    from app.routers.system import observation

    monkeypatch.setattr(settings, "mqtt_tls", True)
    payload = dict(
        product_id="SKU-001",
        state_id=str(uuid4()),
        ts=datetime.now(timezone.utc).isoformat(),
        unit_cost=8,
        current_price=10.4,
        competitor_price=10.5,
        units_on_hand=120,
        day_of_week=2,
        time_of_day_bucket=1,
        sales_history=[12.0] * 14,
        source="store",
    )
    result = await observation(payload, None)
    assert result["accepted"] is True
    assert await database.fetchval("SELECT count(*) FROM store_observations") == 1
    assert await database.fetchval("SELECT count(*) FROM message_outbox") == 1
    assert (
        await database.fetchval(
            "SELECT stock_on_hand FROM products WHERE product_id='SKU-001'"
        )
        == 120
    )


async def test_onboarding_upgrade_preserves_existing_store(database):
    from pathlib import Path

    schema = "upgrade_" + uuid4().hex
    async with database.pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute(f"CREATE SCHEMA {schema}")
            await conn.execute(f"SET LOCAL search_path TO {schema}")
            await conn.execute("""CREATE TABLE users(username TEXT PRIMARY KEY);
                CREATE TABLE products(product_id TEXT PRIMARY KEY,category TEXT);
                CREATE TABLE store_settings(id BOOLEAN PRIMARY KEY,
                    store_name TEXT NOT NULL DEFAULT 'SJSU Market');
                INSERT INTO products VALUES('SKU-001','Grocery');
                INSERT INTO store_settings VALUES(TRUE,'Existing store');""")
            await conn.execute(
                Path("infra/postgres/migrations/003-dev-onboarding.sql").read_text()
            )
            row = await conn.fetchrow("SELECT * FROM store_settings")
            assert row["store_name"] == "Existing store"
            assert row["onboarded_at"] is not None
            assert await conn.fetchval("SELECT category FROM products") == "Grocery"
            assert await conn.fetchval("SELECT name FROM store_categories") == "Grocery"
            await conn.execute(f"DROP SCHEMA {schema} CASCADE")


async def test_pipeline_readiness_distinguishes_current_and_old_activity(database):
    from app.routers.system import status

    empty = await status(None)
    assert not any(stage["recent"] for stage in empty["pipeline"])
    p = proposal(agent_version="dqn-current")
    await submit(p)
    await database.execute("UPDATE shelf_labels SET emulated=true,last_seen_at=now()")
    active = await status(None)
    assert active["latest_pricing_model"] == "dqn-current"
    assert next(s for s in active["pipeline"] if s["stage"] == "pricing")["recent"]
    assert next(s for s in active["pipeline"] if s["stage"] == "receiver")["recent"]
    await database.execute("UPDATE proposals SET ts=now()-interval '10 minutes'")
    old = await status(None)
    assert not next(s for s in old["pipeline"] if s["stage"] == "pricing")["recent"]


async def test_a_silent_lcd_label_goes_offline_after_three_missed_heartbeats(database):
    """The sweep ran with untyped parameters inside a CASE and failed on every tick,
    so a label that stopped reporting stayed "online" for hours."""
    await database.execute("DELETE FROM shelf_labels WHERE product_id='SKU-001'")
    await database.execute(
        """INSERT INTO shelf_labels(label_id,kind,product_id,status,last_seen_at)
           VALUES('SHLF-0142','lcd','SKU-001','online',now()-interval '4 minutes')"""
    )
    assert await ingest.mark_stale_labels() == 1
    assert await database.fetchval(
        "SELECT status FROM shelf_labels WHERE label_id='SHLF-0142'"
    ) == "offline", "an LCD heartbeats every minute: three missed and it is offline"
    # The same silence is nothing for an e-ink tag, which sleeps between check-ins.
    await database.execute(
        "UPDATE shelf_labels SET kind='eink',status='online',last_seen_at=now()-interval '4 minutes' WHERE label_id='SHLF-0142'"
    )
    assert await ingest.mark_stale_labels() == 0
    assert await database.fetchval("SELECT status FROM shelf_labels WHERE label_id='SHLF-0142'") == "online"


async def test_a_hold_withdraws_the_products_stale_suggestion(database):
    """A later run that finds nothing to change takes the earlier suggestion off the
    manager's desk: the agent's newest word on a product replaces its older one."""
    stale = proposal(proposed_price=11.4)
    await submit(stale)
    assert await database.fetchval("SELECT status FROM proposals WHERE decision_id=$1", stale["decision_id"]) == "pending"
    held = proposal(proposed_price=10.4, current_price=10.4, reason_tag="No change needed")
    await submit(held)
    rows = {str(r["decision_id"]): r["status"] for r in await database.fetch("SELECT decision_id,status FROM proposals")}
    assert rows[held["decision_id"]] == "hold"
    assert rows[stale["decision_id"]] == "superseded", "the stale card left the queue"
    assert await database.fetchval("SELECT count(*) FROM proposals WHERE status='pending'") == 0
