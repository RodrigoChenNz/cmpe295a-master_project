"""Basic checks on the demo platform pieces that do not need a database:
the retail calendar, the mock competitors, the keyed ingest pool, the read
cache and the shopper agent's view of a checkout."""

import asyncio
import importlib.util
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for extra in (ROOT, ROOT / "services" / "dashboard-api"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from retail.calendar import active, season_factor  # noqa: E402


def competitors_module():
    # The competitors service is a single file named app.py, and `app` is also the
    # API package, so load it by path.
    spec = importlib.util.spec_from_file_location("competitors_app", ROOT / "services" / "competitors" / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_calendar_black_friday_lifts_electronics_not_dairy():
    day = date(2026, 11, 28)
    factor, names = season_factor("Electronics", day)
    assert factor > 1.2 and any("Black Friday" in n for n in names)
    assert season_factor("Dairy", day)[0] == pytest.approx(1.0)
    assert not active("Dairy", date(2026, 3, 3))


def test_calendar_factor_is_bounded():
    for category in ("Dairy", "Electronics", "Clothing", "Produce", "Unknown"):
        for month in range(1, 13):
            factor, _ = season_factor(category, date(2026, month, 15))
            assert 0.7 <= factor <= 1.6


def test_competitor_quotes_are_deterministic_and_someone_always_stocks_it():
    competitors = competitors_module()

    row = {"product_id": "SKU-015", "name": "TV", "category": "Electronics", "unit_cost": 338}
    day = date(2026, 12, 1)
    first = competitors.quote("megamart", row, day)
    assert first == competitors.quote("megamart", row, day)
    assert first["price_minor"] % 10 == 9
    assert first["price_minor"] > 338 * 100
    for sku in (f"SKU-{i:03d}" for i in range(1, 400)):
        assert any(competitors.in_stock(store, sku, day) for store in competitors.STORES)


def test_keyed_pool_keeps_one_products_order_and_runs_products_in_parallel():
    from app.pool import KeyedPool

    seen = []
    running = set()
    peak = 0

    async def handler(topic, raw):
        nonlocal peak
        running.add(topic)
        peak = max(peak, len(running))
        await asyncio.sleep(0.01)
        seen.append((topic, raw))
        running.discard(topic)

    async def run():
        pool = KeyedPool(handler, workers=4)
        pool.start()
        for i in range(5):
            await pool.submit("retail/state/SKU-001", str(i).encode())
        for sku in ("SKU-002", "SKU-003", "SKU-004"):
            await pool.submit(f"retail/state/{sku}", b"x")
        for _ in range(200):
            if not pool.depth and len(seen) == 8:
                break
            await asyncio.sleep(0.01)
        await pool.stop()
        return pool

    pool = asyncio.run(run())
    same = [raw for topic, raw in seen if topic.endswith("SKU-001")]
    assert same == [b"0", b"1", b"2", b"3", b"4"]
    assert pool.handled == 8 and pool.failed == 0
    assert peak > 1


def test_read_cache_remembers_and_invalidates():
    from app import cache

    calls = 0

    async def producer():
        nonlocal calls
        calls += 1
        return {"n": calls}

    async def run():
        cache._local.clear()
        a = await cache.remember("storefront:test", 5, producer)
        b = await cache.remember("storefront:test", 5, producer)
        cache.invalidate("storefront:")
        c = await cache.remember("storefront:test", 5, producer)
        return a, b, c

    a, b, c = asyncio.run(run())
    assert a == b == {"n": 1}
    assert c == {"n": 2}


def test_shopper_summarises_a_checkout_and_an_offer():
    from agents.shopper.store import Store

    session = {
        "id": "c1",
        "status": "ready_for_complete",
        "line_items": [{"id": "SKU-001", "item": {"id": "SKU-001", "title": "Milk", "price": 329}, "quantity": 2}],
        "totals": [{"type": "subtotal", "amount": 658}, {"type": "total", "amount": 658}],
        "messages": [],
    }
    out = Store._summary(session)
    assert out["lines"][0]["unit_price"] == "$3.29" and out["totals"]["total"] == "$6.58"
    offer = {
        "offer_id": "o1",
        "status": "countered",
        "payload": {
            "line_items": [{"id": "SKU-001", "quantity": 12, "unit_price": {"amount": 300, "currency": "USD"}}],
            "counter": {"line_items": [{"id": "SKU-001", "quantity": 12, "unit_price": {"amount": 315, "currency": "USD"}}]},
            "response_note": "Counter.",
        },
    }
    view = Store._offer(offer)
    assert view["counter"][0]["unit_price"] == "$3.15" and view["note_from_store"] == "Counter."


def test_product_tiles_match_the_generator_and_the_reset_finds_them():
    spec = importlib.util.spec_from_file_location("product_art", ROOT / "tools" / "product_art.py")
    art = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(art)
    assert art.main(["--check"]) == 0, "run python tools/product_art.py and commit infra/demo/images"

    from app.commerce import demo

    assert demo.images_dir() == ROOT / "infra" / "demo" / "images"
    url = demo.picture("SKU-001")
    assert url and url.startswith("/static/products/SKU-001.svg?v=") and len(url.split("?v=")[1]) == 8
    assert demo.picture("SKU-999") is None


def test_hosted_broker_gives_shelf_labels_a_read_only_login_and_the_firmware_compiles():
    conf = (ROOT / "infra" / "mosquitto" / "mosquitto.cloud.conf").read_text()
    directives = [line.split()[0] for line in conf.splitlines() if line.strip() and not line.startswith("#")]
    assert directives[0] == "per_listener_settings", "must come before any listener"
    public = conf.split("listener 1884", 1)[1]
    assert "allow_anonymous false" in public and "password_file" in public and "acl_file" in public
    acl = (ROOT / "infra" / "mosquitto" / "acl.shelf").read_text()
    rules = [line.split() for line in acl.splitlines() if line.startswith("topic")]
    assert ["topic", "read", "retail/price/+"] in rules
    writable = [r[2] for r in rules if r[1] in ("write", "readwrite")]
    assert writable == ["retail/shelf/+"], "labels may publish only their own shelf reports"

    import py_compile

    for name in ("main.py", "lcd.py", "config.example.py"):
        py_compile.compile(str(ROOT / "edge" / "esp32-lcd" / name), doraise=True)
    main = (ROOT / "edge" / "esp32-lcd" / "main.py").read_text()
    assert 'getattr(config, "MQTT_USER", None)' in main


def test_ingest_pool_restarts_cleanly_on_a_new_event_loop():
    """A module-level pool outlives the event loop of the first bus run (every test
    gets its own loop); the next run must get live workers and fresh queues."""
    import asyncio

    from app.pool import KeyedPool

    seen = []

    async def handler(topic, payload):
        seen.append((topic, payload))

    pool = KeyedPool(handler, workers=2)

    async def one_run(topic):
        pool.start()
        await pool.submit(topic, b"{}")
        await asyncio.wait_for(asyncio.gather(*(q.join() for q in pool.queues)), 2)
        await pool.stop()

    asyncio.run(one_run("retail/shelf/SHLF-001"))
    asyncio.run(one_run("retail/shelf/SHLF-002"))
    assert [t for t, _ in seen] == ["retail/shelf/SHLF-001", "retail/shelf/SHLF-002"]
    assert pool.tasks == [] and pool.handled == 2


async def test_demo_reset_retries_after_a_deadlock(monkeypatch):
    """TRUNCATE can meet an ingest worker mid-write; Postgres aborts one side.
    The endpoint tries again instead of answering 500 at the booth."""
    import asyncpg

    from app.commerce import demo

    calls = []

    async def flaky(user):
        calls.append(user)
        if len(calls) < 3:
            raise asyncpg.DeadlockDetectedError("deadlock detected")
        return {"products": 26}

    monkeypatch.setattr(demo, "_reset", flaky)
    monkeypatch.setattr(demo, "require_demo_mode", lambda: None)
    monkeypatch.setattr(demo.asyncio, "sleep", _no_sleep)
    assert await demo.reset(user="manager") == {"products": 26}
    assert len(calls) == 3


async def _no_sleep(_seconds):
    return None


def test_device_emulator_stands_in_only_for_the_labels_it_is_told_to(monkeypatch):
    from retail.workers import emulated_labels

    monkeypatch.delenv("EMULATE_LABELS", raising=False)
    assert emulated_labels() is None, "default: every paired label (tests, software-only stacks)"
    monkeypatch.setenv("EMULATE_LABELS", "")
    assert emulated_labels() == set(), "compose default: real displays only"
    monkeypatch.setenv("EMULATE_LABELS", "SHLF-0142, SHLF-0121")
    assert emulated_labels() == {"SHLF-0142", "SHLF-0121"}
    monkeypatch.setenv("EMULATE_LABELS", "*")
    assert emulated_labels() is None


def test_baseline_and_seed_carry_no_labels_but_every_product_has_a_picture():
    import json

    base = json.loads((ROOT / "infra" / "demo" / "baseline.json").read_text())
    assert base["labels"] == {}, "labels come only from real devices"
    seed = (ROOT / "infra" / "postgres" / "03-seed.sql").read_text()
    assert "INSERT INTO shelf_labels" not in seed and "INSERT INTO label_pushes" not in seed
    for pid in base["products"]:
        assert (ROOT / "infra" / "demo" / "images" / f"{pid}.svg").is_file()
        assert f"('{pid}', '/static/products/{pid}.svg?v=" in seed, pid


def test_label_config_follows_exactly_the_store_it_was_flashed_for():
    spec = importlib.util.spec_from_file_location("label_config", ROOT / "tools" / "label_config.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    env = {"LABEL_WIFI_SSID": "Booth", "LABEL_WIFI_PASSWORD": "pw", "LAN_HOST": "10.0.0.5",
           "HOSTED_HOST": "store.example", "HOSTED_MQTT_USER": "shelf", "HOSTED_MQTT_PASSWORD": "secret"}
    for target, host in (("hosted", "store.example"), ("local", "10.0.0.5")):
        ns = {}
        exec(compile(mod.render(env, target=target), "config.py", "exec"), ns)
        assert ns["WIFI"] == [("Booth", "pw")]
        assert ns["BROKER"]["name"] == ("hosted" if target == "hosted" else "laptop") and ns["BROKER"]["host"] == host
        assert "BROKERS" not in ns, "one store only; the board never switches"
        assert [d["label"] for d in ns["DISPLAYS"]] == ["SHLF-0142", "SHLF-0121"]
        assert ns["DYNAMIC_MAP"] is True, "the board follows the console's display map"
    assert "password" not in mod.render(env, target="local")
    import pytest

    with pytest.raises(ValueError):
        mod.render(env, target="both")
    with pytest.raises(ValueError):
        mod.render({"LAN_HOST": "10.0.0.5"}, target="local")
