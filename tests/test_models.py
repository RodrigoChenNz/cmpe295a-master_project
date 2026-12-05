from decimal import Decimal
from pathlib import Path
import json

import pytest
from jsonschema import ValidationError

from retail.pricing import RULES, RulePolicy
from retail.explain import explanation, headline, rationale, reason_tag
from retail.forecasting import forecast, inventory_estimate
from retail.device import DisplayStore
from retail.contracts import validate, validator
from app.gate import evaluate

STATE = dict(
    current_price=12.50,
    competitor_price=13.40,
    units_on_hand=160,
    sales_history=[18] * 21 + [24] * 7,
    unit_cost=8,
)


@pytest.mark.parametrize(
    "current,proposed,threshold,expected",
    [
        ("10", "10.50", "5", True),
        ("10", "10.51", "5", False),
        ("10", "9.50", "5", True),
        ("10", "10", None, False),
        ("0", "10", "5", False),
        ("10", "10", "0", True),
        ("10", "10.01", "0", False),
    ],
)
def test_gate_decimal_boundaries(current, proposed, threshold, expected):
    assert (
        evaluate(
            current_price=Decimal(current),
            proposed_price=Decimal(proposed),
            min_price=Decimal("8"),
            max_price=Decimal("12"),
            auto_approve_pct=Decimal(threshold) if threshold is not None else None,
        ).auto_approve
        == expected
    )


def test_rule_proposal_is_additive_bounded_and_explained():
    result = RulePolicy().propose(STATE, cost=8, minimum=8.4, maximum=15.2, dead_stock_risk=0.1)
    assert result.base + sum(c["value"] for c in result.contributions) == result.price
    assert {c["feature"] for c in result.contributions} == set(RULES)
    assert 8.4 <= float(result.price) <= 15.2
    assert str(result.price)[-1] == "9"  # psychological price ending
    assert result.shap == sorted(result.shap, key=lambda c: abs(c["value"]), reverse=True)
    body = explanation(result)
    assert body["method"] == "additive_rules"
    assert body["base_value"] + sum(c["value"] for c in body["shap"]) == pytest.approx(
        float(result.price), abs=1e-6
    )
    assert len(reason_tag(result)) <= 16
    assert "rules-1.0" in rationale(result)
    validate(
        "explain",
        dict(
            product_id="SKU-001",
            decision_id="8f5b3d0e-7b1a-4e9b-9c7d-1234567890ab",
            ts="2026-11-30T00:00:00Z",
            **body,
        ),
    )


def test_owner_limits_and_damping_are_explained():
    tight = RulePolicy().propose(STATE, cost=8, minimum=8.4, maximum=12.59)
    assert float(tight.price) <= 12.59
    assert any(c["feature"] == "owner_limits" and c["value"] != 0 for c in tight.contributions)
    loud = RulePolicy().propose(STATE, cost=8, minimum=8.4, maximum=15.2)
    quiet = RulePolicy(damping=0.5).propose(STATE, cost=8, minimum=8.4, maximum=15.2)
    assert abs(float(quiet.price) - 12.50) <= abs(float(loud.price) - 12.50) + 0.1
    flat = RulePolicy().propose(
        {**STATE, "competitor_price": 12.50, "sales_history": [18] * 28},
        cost=8, minimum=8.4, maximum=15.2,
    )
    assert float(flat.price) in (12.49, 12.50, 12.59)
    assert reason_tag(flat) in ("No change", "Price check")


def test_forecast_chronological_baselines():
    history = list(range(1, 29))
    assert list(forecast(history)) == history[-7:]
    assert inventory_estimate(history, 200)["risk"] >= 0
    with pytest.raises(ValueError):
        forecast([1, float("nan")] * 4)


def test_all_schemas_and_examples():
    for f in Path("contracts").glob("*.schema.json"):
        family = f.name.split(".")[0]
        validator(family)
        for example in json.loads(f.read_text()).get("examples", []):
            validate(family, example)


def test_decimal_money_and_reason_validation():
    p = json.loads(Path("contracts/proposal.schema.json").read_text())["examples"][0]
    validate("proposal", p)
    p["proposed_price"] = 12.999
    with pytest.raises(ValidationError):
        validate("proposal", p)
    p["proposed_price"] = 12.99
    p["reason_tag"] = "x" * 17
    with pytest.raises(ValidationError):
        validate("proposal", p)


def test_device_durable_replay_and_stale_update(tmp_path):
    file = tmp_path / "device.sqlite3"
    store = DisplayStore(file)
    p = dict(
        product_id="SKU-001",
        publication_id=2,
        price=12.99,
        reason_tag="Inventory high",
        display_name="MILK",
    )
    first = store.receive("SHLF-001", p)
    assert first["emulated"] is True
    assert len(first["line1"]) <= 16 and len(first["line2"]) <= 16
    store.conn.close()
    store = DisplayStore(file)
    assert store.receive("SHLF-001", p) == first
    assert store.receive("SHLF-001", p | {"publication_id": 1, "price": 9.99}) == first
    store.conn.close()


def test_headline_reads_like_a_store_manager_talks():
    busy = RulePolicy().propose(
        {**STATE, "sales_history": [10] * 21 + [30] * 7, "units_on_hand": 400},
        cost=8, minimum=8.4, maximum=15.2,
    )
    line = headline(busy)
    assert line.startswith("Demand spike") and line.endswith(", price up") and len(line) <= 60
    spoiling = RulePolicy().propose(
        {**STATE, "units_on_hand": 5000, "sales_history": [18] * 28, "competitor_price": 12.5},
        cost=8, minimum=8.4, maximum=15.2, dead_stock_risk=0.9,
    )
    assert "risk of spoiling" in headline(spoiling, category="Dairy")
    assert "risk of spoiling" not in headline(spoiling, category="Electronics")
    assert headline(spoiling, category="Dairy").endswith(", price cut")
    flat = RulePolicy().propose(
        {**STATE, "competitor_price": 12.50, "sales_history": [18] * 28},
        cost=8, minimum=8.4, maximum=15.2,
    )
    assert headline(flat) in ("No change needed", "Rounded to a 9, price up", "Rounded to a 9, price cut")
    seasonal = RulePolicy().propose(STATE, cost=8, minimum=8.4, maximum=15.2, season=1.4)
    assert "Black Friday demand" in headline(seasonal, events=["Black Friday"])
