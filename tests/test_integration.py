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


async def test_linking_an_lcd_label_moves_its_board_through_the_display_map(database, monkeypatch):
    """A Wi-Fi LCD has no device id for a label config: the console tells its
    board which product to show through the retained display map, sent before
    the price so the board can confirm that price."""
    from app import auth, gate
    from app.routers import labels

    await database.execute("""INSERT INTO products(product_id,name,unit_cost,min_price,max_price,auto_approve_pct,stock_on_hand)
        VALUES('SKU-003','Free range eggs',3,4,8,5,50)""")
    await database.execute("""INSERT INTO price_history(product_id,price,reason_tag,approval,approved_by,ts)
        VALUES('SKU-003',5.99,'Initial price','manager','fixture',now()-interval '1 day')""")
    await database.execute("INSERT INTO shelf_labels(label_id,kind) VALUES('SHLF-002','eink')")
    sent = []

    async def publish(topic, payload, **kwargs):
        sent.append((topic, payload, kwargs.get("retain")))
        return True

    monkeypatch.setattr(bus, "publish", publish)
    user = auth.CurrentUser("tester", "Test Manager", "manager", "tester@example.com")

    def maps():
        return [p for t, p, retain in sent if t == gate.DISPLAY_MAP_TOPIC and retain]

    await labels.pair("SHLF-001", labels.PairBody(product_id=None), user)
    assert maps()[-1]["displays"] == [{"label": "SHLF-001", "sku": None, "name": None}], \
        "unlinked: the board shows Not linked; the e-ink label is not on the map"

    await labels.pair("SHLF-001", labels.PairBody(product_id="SKU-003"), user)
    assert maps()[-1]["displays"] == [{"label": "SHLF-001", "sku": "SKU-003", "name": "FREE RANGE EGGS"}]
    # The price follows through the outbox, so the board already shows SKU-003
    # when it arrives and draws (and confirms) the console's exact lines.
    assert await database.fetchval(
        "SELECT count(*) FROM label_pushes WHERE label_id='SHLF-001' AND product_id='SKU-003'"
    ) == 1

    sent.clear()
    await database.execute("UPDATE products SET name='Brown eggs' WHERE product_id='SKU-003'")
    await gate.republish_product_labels("SKU-003")
    assert maps()[-1]["displays"][0]["name"] == "BROWN EGGS", "a rename reaches line 1"


async def test_a_product_has_several_labels_and_several_places(database, monkeypatch):
    """A product may have several labels (migration 019) and be in several
    locations (migration 020). It is listed once, a price goes to each label and
    each confirms on its own, and its places are set on the Locations page, not
    by its labels."""
    from app import auth, gate
    from app.routers import labels, products

    await database.execute(
        "INSERT INTO location_levels(depth,name) VALUES(1,'Zone'),(2,'Aisle') ON CONFLICT DO NOTHING"
    )
    await database.execute(
        """INSERT INTO locations(location_id,parent_id,name,depth) VALUES
             ('T-HALL',NULL,'Test hall',1),
             ('T-AISLE','T-HALL','Test aisle',2),
             ('T-END','T-HALL','Test endcap',2)
           ON CONFLICT DO NOTHING"""
    )
    sent = []

    async def publish(topic, payload, **kwargs):
        sent.append(topic)
        return True

    monkeypatch.setattr(bus, "publish", publish)
    user = auth.CurrentUser("tester", "Test Manager", "manager", "tester@example.com")

    # A new LCD label takes the next free id, and a second label on the same
    # product is no longer refused.
    new = await labels.register_label(labels.RegisterLabel(kind="lcd"), user)
    assert new["label_id"].startswith("SHLF-") and new["label_id"] != "SHLF-001"
    await labels.pair("SHLF-001", labels.PairBody(product_id="SKU-001"), user)
    await labels.pair(new["label_id"], labels.PairBody(product_id="SKU-001"), user)

    # Labels alone do not place it: it is in no location until it is put there.
    where, params = products._where(None, [], [], [], "all", "unassigned")
    assert "SKU-001" in [r["product_id"] for r in await database.fetch(
        f"SELECT product_id FROM shelfiq_products WHERE {where}", *params)]

    from app.routers import locations
    for place in ("T-AISLE", "T-END"):
        added = await locations.place_products(place, locations.PlaceProductsBody(product_ids=["SKU-001"]), user)
        assert added["count"] == 1
    again = await locations.place_products("T-END", locations.PlaceProductsBody(product_ids=["SKU-001"]), user)
    assert again["count"] == 0, "placing it twice in one location adds nothing"

    row = await database.fetchrow(
        "SELECT label_count, place_count, label_ids, location_paths FROM shelfiq_products WHERE product_id='SKU-001'"
    )
    assert (row["label_count"], row["place_count"]) == (2, 2)
    assert sorted(row["label_ids"]) == sorted(["SHLF-001", new["label_id"]])
    assert list(row["location_paths"]) == ["Test hall › Test aisle", "Test hall › Test endcap"]
    assert await database.fetchval("SELECT count(*) FROM shelfiq_products WHERE product_id='SKU-001'") == 1

    detail = await products.get_product("SKU-001", user)
    assert [l["label_id"] for l in detail["labels"]] == sorted(["SHLF-001", new["label_id"]])

    # The Locations tree counts it in each place, and once for the hall.
    tree = (await locations.list_locations(user))["tree"]
    hall = next(n for n in tree if n["location_id"] == "T-HALL")
    assert hall["descendant_products"] == 1 and "_products" not in hall
    assert {c["location_id"]: c["product_count"] for c in hall["children"]} == {"T-AISLE": 1, "T-END": 1}

    # Filtering on the hall finds it once; it is not "unassigned".
    for location, expected in (("T-HALL", ["SKU-001"]), ("T-END", ["SKU-001"]), ("unassigned", [])):
        where, params = products._where(None, [], [], [], "all", location)
        found = [r["product_id"] for r in await database.fetch(
            f"SELECT product_id FROM shelfiq_products WHERE {where}", *params)]
        assert found == expected, location

    # One price, one push per label; the activity row is pending until both confirm.
    result = await gate.publish_price(
        product_id="SKU-001", price=Decimal("10.90"), reason_tag="", approval="manager",
        approved_by="tester", decision_id=None, agent_version=None,
    )
    assert len(result["label_push_ids"]) == 2
    activity = "SELECT shelf_result, label_count FROM shelfiq_activity WHERE id=$1"
    row = await database.fetchrow(activity, result["history_id"])
    assert (row["shelf_result"], row["label_count"]) == ("pending", 2)
    await database.execute("UPDATE label_pushes SET result='confirmed' WHERE id=$1", result["label_push_ids"][0])
    assert (await database.fetchrow(activity, result["history_id"]))["shelf_result"] == "pending"
    await database.execute("UPDATE label_pushes SET result='confirmed' WHERE id=$1", result["label_push_ids"][1])
    assert (await database.fetchrow(activity, result["history_id"]))["shelf_result"] == "confirmed"

    # A suggestion is listed once, with how many labels its price would reach.
    await submit(proposal())
    queue = await database.fetch("SELECT label_count FROM shelfiq_review_queue WHERE product_id='SKU-001'")
    assert [r["label_count"] for r in queue] == [2]

    # Unlinking one label leaves the other.
    await labels.pair(new["label_id"], labels.PairBody(product_id=None), user)
    assert await database.fetchval(
        "SELECT label_ids FROM shelfiq_products WHERE product_id='SKU-001'") == ["SHLF-001"]

    # Moving it from the hall to a place inside it is one step: it leaves the
    # hall and lands in the aisle, where it already was, so only the hall goes.
    await locations.place_products("T-HALL", locations.PlaceProductsBody(product_ids=["SKU-001"]), user)
    assert await database.fetchval(
        "SELECT place_count FROM shelfiq_products WHERE product_id='SKU-001'") == 3
    await locations.move_product("T-HALL", "SKU-001", locations.MoveProductBody(to_location_id="T-AISLE"), user)
    assert list(await database.fetchval(
        "SELECT location_paths FROM shelfiq_products WHERE product_id='SKU-001'")) == [
        "Test hall › Test aisle", "Test hall › Test endcap"]
    import pytest
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        await locations.move_product("T-HALL", "SKU-001", locations.MoveProductBody(to_location_id="T-END"), user)

    # Taking it out of one place leaves the other; deleting that location
    # takes it out of the last one.
    await locations.remove_product("T-END", "SKU-001", user)
    assert await database.fetchval(
        "SELECT location_paths FROM shelfiq_products WHERE product_id='SKU-001'") == ["Test hall › Test aisle"]
    impact = await locations.impact("T-HALL", user)
    assert impact["products"] == 1
    await database.execute("DELETE FROM locations WHERE location_id='T-HALL'")
    assert await database.fetchval(
        "SELECT place_count FROM shelfiq_products WHERE product_id='SKU-001'") == 0
