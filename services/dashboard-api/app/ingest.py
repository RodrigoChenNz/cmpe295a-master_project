"""Schema-validated, duplicate-safe MQTT ingestion and device acknowledgements."""

import logging
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import HTTPException
from jsonschema import ValidationError
from retail.contracts import loads, validate
from . import bus, db, decisions, labels_in

log = logging.getLogger("shelfiq.ingest")


def _when(value):
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Timestamps must include a timezone")
    return dt


async def handle(topic, raw):
    # Console-owned label topics (not contracts, like blink): only the console
    # and the edge (tools/lora_bridge.py) read them.
    if topic.startswith("retail/label/"):
        return await _label_topic(topic, raw)
    try:
        p = loads(raw)
        family = topic.split("/")[1]
        if family not in {"proposal", "explain", "inventory", "state", "shelf"}:
            return False
        validate(family, p)
        key = "label_id" if family == "shelf" else "product_id"
        if p[key] != topic.rsplit("/", 1)[-1]:
            raise ValueError("Topic and payload identifiers disagree")
        timestamp = _when(p["ts"])
        if (timestamp - datetime.now(timezone.utc)).total_seconds() > 300:
            raise ValueError("Timestamp is more than five minutes in the future")
        await {
            "proposal": _proposal,
            "explain": _explain,
            "inventory": _inventory,
            "state": _state,
            "shelf": _shelf,
        }[family](p)
        return True
    except (ValueError, TypeError, KeyError, ValidationError) as exc:
        log.warning("Rejected %s: %s", topic, exc)
        return False
    except Exception:
        log.exception("Ingestion failed on %s", topic)
        return False


async def _label_topic(topic, raw):
    try:
        if topic.endswith("/config"):
            # A retained label config, replayed when this service connects (and
            # echoed when it publishes one). Before parsing: empty is a deletion.
            await labels_in.config_seen(topic.split("/")[2], raw)
            return True
        if topic == "retail/label/discovered":
            p = loads(raw)
            if not isinstance(p, dict):
                raise ValueError("Payload must be an object")
            await labels_in.discovered(p)
            return True
        return False
    except (ValueError, TypeError, KeyError) as exc:
        log.warning("Rejected %s: %s", topic, exc)
        return False
    except Exception:
        log.exception("Ingestion failed on %s", topic)
        return False


async def _proposal(p):
    product_id = p["product_id"]
    decision_id = p["decision_id"]
    now = datetime.now(timezone.utc)
    expires = _when(p["expires_at"])
    created = _when(p["ts"])
    if expires <= created:
        raise ValueError("Expiry must follow creation")
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            if not await conn.fetchval(
                "SELECT product_id FROM products WHERE product_id=$1 FOR UPDATE", product_id
            ):
                raise ValueError("Unknown product")
            if await conn.fetchval("SELECT 1 FROM proposals WHERE decision_id=$1", decision_id):
                return
            latest = await conn.fetchval(
                "SELECT max(ts) FROM proposals WHERE product_id=$1", product_id
            )
            # Suggestions do not lapse: a card leaves the queue only by a decision
            # or by a newer, different proposal for the same product.
            status = "superseded" if latest and created <= latest else "pending"
            if status == "pending" and Decimal(str(p["proposed_price"])) == Decimal(
                str(p["current_price"])
            ):
                # The agent looked and chose not to move the price. Recorded and
                # counted by its run, explained like any other, but no decision
                # for a manager: it never reaches the inbox.
                status = "hold"
            duplicate_of = None
            if status == "pending" and not await conn.fetchval(
                "SELECT EXISTS(SELECT 1 FROM agent_price_jobs WHERE decision_id=$1)",
                decision_id,
            ):
                if await conn.fetchval(
                    """SELECT EXISTS(SELECT 1 FROM proposals p JOIN agent_price_jobs j USING(decision_id)
                    WHERE p.product_id=$1 AND p.status='pending')""",
                    product_id,
                ):
                    status = "superseded"
                else:
                    # The live worker proposes again every few seconds. When nothing has
                    # changed (same prices, same reason, same policy) the card a manager
                    # is reading keeps its id; the newcomer is filed as superseded by it.
                    # Otherwise every Approve raced a fifteen-second clock.
                    twin = await conn.fetchrow(
                        """SELECT decision_id FROM proposals WHERE product_id=$1 AND status='pending'
                        AND proposed_price=$2 AND current_price=$3
                        AND reason_tag=$4 AND agent_version=$5 ORDER BY ts DESC LIMIT 1""",
                        product_id,
                        Decimal(str(p["proposed_price"])),
                        Decimal(str(p["current_price"])),
                        p["reason_tag"],
                        p["agent_version"],
                    )
                    if twin:
                        status, duplicate_of = "superseded", twin["decision_id"]
            if status in ("pending", "hold"):
                # The agent's newest word on this product replaces its older one: a new
                # suggestion takes the pending card's place, and a hold ("no change")
                # withdraws it, so the manager is never asked about a stale suggestion.
                previous = await conn.fetch(
                    """UPDATE proposals SET status='superseded',decided_at=now(),decided_by='system'
                    WHERE product_id=$1 AND status='pending' RETURNING *""",
                    product_id,
                )
                for row in previous:
                    await decisions.outcome(conn, row, "superseded", "system")
            await conn.execute(
                """INSERT INTO proposals(decision_id,product_id,proposed_price,current_price,
                reason_tag,agent_version,status,expires_at,ts,agent_confidence,rationale,decided_at,decided_by,headline)
                VALUES($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14)""",
                decision_id,
                product_id,
                Decimal(str(p["proposed_price"])),
                Decimal(str(p["current_price"])),
                p["reason_tag"],
                p["agent_version"],
                status,
                expires,
                created,
                Decimal(str(p["confidence"])) if p.get("confidence") is not None else None,
                p.get("rationale"),
                None if status == "pending" else now,
                None if status == "pending" else "system",
                (p.get("headline") or None),
            )
            await conn.execute(
                """INSERT INTO agent_audit_log(event_type,product_id,decision_id,actor,detail)
                VALUES('proposal_received',$1,$2,$3,$4)""",
                product_id,
                decision_id,
                p["agent_version"],
                {"status": status, "duplicate_of": str(duplicate_of)} if duplicate_of else {"status": status},
            )
            pending = await conn.fetchval(
                "DELETE FROM pending_explanations WHERE decision_id=$1 RETURNING payload",
                decision_id,
            )
            if pending:
                try:
                    await _store_explanation(conn, pending, p)
                except ValueError:
                    log.warning("Discarded non-additive early explanation for %s", decision_id)
    if status == "pending":
        try:
            applied = await decisions.decide(decision_id, actor="policy", automatic=True)
        except HTTPException:
            applied = None
        if not applied:
            bus.emit(
                "proposal", product_id=product_id, decision_id=decision_id, needs_human=True
            )


async def auto_approve(decision_id):
    return await decisions.decide(decision_id, actor="policy", automatic=True)


async def _store_explanation(conn, p, proposal):
    if p["product_id"] != proposal["product_id"]:
        raise ValueError("Explanation belongs to another product")
    total = Decimal(str(p["base_value"])) + sum(Decimal(str(x["value"])) for x in p["shap"])
    if abs(total - Decimal(str(proposal["proposed_price"]))) > Decimal(".005"):
        raise ValueError("Explanation does not reconstruct the proposed price")
    await conn.execute(
        """INSERT INTO shap_vectors(decision_id,product_id,base_value,shap,ts,metadata)
        VALUES($1,$2,$3,$4,$5,$6) ON CONFLICT(decision_id) DO NOTHING""",
        p["decision_id"],
        p["product_id"],
        Decimal(str(p["base_value"])),
        p["shap"],
        _when(p["ts"]),
        {k: p[k] for k in ["method", "target", "reference"] if k in p},
    )


async def _explain(p):
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            if not await conn.fetchval(
                "SELECT product_id FROM products WHERE product_id=$1 FOR UPDATE",
                p["product_id"],
            ):
                raise ValueError("Unknown product")
            proposal = await conn.fetchrow(
                "SELECT * FROM proposals WHERE decision_id=$1", p["decision_id"]
            )
            if proposal is None:
                await conn.execute(
                    "INSERT INTO pending_explanations(decision_id,payload) VALUES($1,$2) ON CONFLICT DO NOTHING",
                    p["decision_id"],
                    p,
                )
            else:
                await _store_explanation(conn, p, proposal)
    bus.emit("explain", product_id=p["product_id"], decision_id=p["decision_id"])


async def _inventory(p):
    if not await db.fetchval("SELECT 1 FROM products WHERE product_id=$1", p["product_id"]):
        raise ValueError("Unknown product")
    from datetime import date

    await db.execute(
        """INSERT INTO inventory_risk(product_id,dead_stock_risk,predicted_sellby,units_on_hand,model_version,ts)
        VALUES($1,$2,$3,$4,$5,$6) ON CONFLICT(product_id,model_version,ts) DO NOTHING""",
        p["product_id"],
        Decimal(str(p["dead_stock_risk"])),
        date.fromisoformat(str(p["predicted_sellby"])),
        p.get("units_on_hand"),
        p["model_version"],
        _when(p["ts"]),
    )
    bus.emit("inventory", product_id=p["product_id"])


async def _state(p, conn=None):
    if conn is None:
        async with db.pool().acquire() as connection:
            async with connection.transaction():
                await _state(p, connection)
        bus.emit("inventory", product_id=p["product_id"])
        return
    if not await conn.fetchval(
        "SELECT product_id FROM products WHERE product_id=$1 FOR UPDATE",
        p["product_id"],
    ):
        raise ValueError("Unknown product")
    if await conn.fetchval("SELECT 1 FROM store_observations WHERE state_id=$1", p["state_id"]):
        return
    latest = await conn.fetchval(
        "SELECT max(ts) FROM store_observations WHERE product_id=$1", p["product_id"]
    )
    await conn.execute(
        "INSERT INTO store_observations(state_id,product_id,payload,ts) VALUES($1,$2,$3,$4)",
        p["state_id"],
        p["product_id"],
        p,
        _when(p["ts"]),
    )
    if (latest is None or _when(p["ts"]) > latest) and not await conn.fetchval(
        "SELECT (commerce_enabled OR inventory_ledger_enabled) FROM store_settings WHERE id"
    ):
        await conn.execute(
            "UPDATE products SET stock_on_hand=$2 WHERE product_id=$1",
            p["product_id"],
            p["units_on_hand"],
        )


async def _shelf(p):
    # contracts/shelf.schema.json accepts two shapes. A ShelfReport (in_sync,
    # from the e-ink LoRa bridge) goes to labels_in; a ShelfObservation (event +
    # publication_id, from the emulator) is checked against the exact push here.
    if "in_sync" in p:
        await labels_in.shelf_report(p["label_id"], p)
        return
    async with db.pool().acquire() as conn:
        async with conn.transaction():
            label = await conn.fetchrow(
                "SELECT * FROM shelf_labels WHERE label_id=$1 FOR UPDATE", p["label_id"]
            )
            if not label or label["product_id"] != p["product_id"]:
                raise ValueError("Label is not paired with that product")
            await conn.execute(
                """UPDATE shelf_labels SET last_seen_at=now(),firmware=$2,emulated=$3,
                rssi_dbm=$4,battery_pct=$5 WHERE label_id=$1""",
                p["label_id"],
                p["firmware"],
                p["emulated"],
                p.get("rssi"),
                p.get("battery"),
            )
            if p["event"] == "heartbeat" and label["status"] == "offline":
                # Back after an outage. Online if the glass still shows the newest
                # publication, otherwise syncing until the retained price lands and
                # the device confirms it.
                newest = await conn.fetchval(
                    "SELECT max(publication_id) FROM label_pushes WHERE label_id=$1",
                    p["label_id"],
                )
                await conn.execute(
                    "UPDATE shelf_labels SET status=$2 WHERE label_id=$1",
                    p["label_id"],
                    "online" if newest is None or label["last_publication_id"] == newest else "syncing",
                )
            if p["event"] == "rendered":
                push = await conn.fetchrow(
                    "SELECT * FROM label_pushes WHERE label_id=$1 AND publication_id=$2",
                    p["label_id"],
                    p["publication_id"],
                )
                if (
                    not push
                    or push["price"] != Decimal(str(p["price"]))
                    or push["line1"] != p["line1"]
                    or push["line2"] != p["line2"]
                ):
                    raise ValueError(
                        "Acknowledgement content does not match the approved publication"
                    )
                newest = await conn.fetchval(
                    "SELECT max(publication_id) FROM label_pushes WHERE label_id=$1",
                    p["label_id"],
                )
                if p["publication_id"] != newest:
                    return
                await conn.execute(
                    "UPDATE label_pushes SET result='confirmed',settled_at=now() WHERE id=$1",
                    push["id"],
                )
                await conn.execute(
                    """UPDATE shelf_labels SET status='online',last_publication_id=$2,
                    rendered_line1=$3,rendered_line2=$4,rendered_at=$5 WHERE label_id=$1""",
                    p["label_id"],
                    p["publication_id"],
                    p["line1"],
                    p["line2"],
                    _when(p["rendered_at"]),
                )
    bus.emit("labels", changed=[p["label_id"]])


async def expire_lapsed():
    """Housekeeping. Suggestions never lapse: a manager reviews them when there is
    time, and a card leaves the queue only by a decision or by a newer, different
    proposal for the same product. The only thing that ages out here is a parked
    explanation whose proposal never arrived."""
    await db.execute("DELETE FROM pending_explanations WHERE received_at<now()-interval '1 day'")
    return 0


async def settle_label_pushes(timeout_secs=45):
    rows = await db.fetch(
        """UPDATE label_pushes SET result='failed',settled_at=now()
        WHERE result='pending' AND sent_at<now()-make_interval(secs=>$1) RETURNING label_id,publication_id""",
        float(timeout_secs),
    )
    for row in rows:
        await db.execute(
            """UPDATE shelf_labels SET status='failed' WHERE label_id=$1
            AND NOT EXISTS(SELECT 1 FROM label_pushes WHERE label_id=$1 AND publication_id>$2)""",
            row["label_id"],
            row["publication_id"],
        )
    if rows:
        bus.emit("labels", changed=[r["label_id"] for r in rows])
    return len(rows)


# A Wi-Fi LCD label heartbeats every minute (edge/esp32-lcd); three missed beats
# and it is offline. E-ink tags sleep between check-ins and keep the store setting.
LCD_STALE_SECS = 180


async def mark_stale_labels():
    window = await db.fetchval("SELECT label_stale_secs FROM store_settings LIMIT 1")
    rows = await db.fetch(
        """UPDATE shelf_labels SET status='offline' WHERE product_id IS NOT NULL
        AND status<>'offline' AND (last_seen_at IS NULL OR last_seen_at<now()-make_interval(
            secs=>(CASE WHEN kind='lcd' THEN $2::float8 ELSE $1::float8 END))) RETURNING label_id""",
        # E-ink labels check in every 30 minutes; 75 forgives one missed check-in.
        float(window or 4500),
        float(LCD_STALE_SECS),
    )
    if rows:
        bus.emit("labels", changed=[r["label_id"] for r in rows])
    return len(rows)
