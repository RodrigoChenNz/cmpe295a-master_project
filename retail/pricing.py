"""Rule-based repricing with an explanation that is exact by construction.

The price is a sum. Starting from the current price, five named rules each add
or subtract an amount in dollars; the contributions and the base add up to the
proposed price to the cent, so the explanation is the computation itself.

    seasonality      the season or event multiplier for the product's category
    competitor_price a quarter of the gap to the lowest observed competitor
    demand           recent demand against the product's own baseline
    inventory        dead-stock risk pushes down, thin stock pushes up
    owner_limits     whatever the owner's floor and ceiling changed
    rounding         the step to a price ending in 9

Every rule is capped at a few percent of the current price, so one input can
never move a price violently. `damping` scales the four signal rules by
(1 - damping); the nightly run derives it from the owner's past verdicts.
"""

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from statistics import fmean

VERSION = "rules-1.0"
CENT = Decimal("0.01")
RULES = ("seasonality", "competitor_price", "demand", "inventory", "owner_limits", "rounding")


def cents(value):
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def clamp(value, limit):
    return max(-limit, min(limit, value))


def ends_in_nine(price, minimum, maximum):
    """Nearest price whose cents end in 9, kept inside the owner's limits."""
    p = int(price * 100)
    lower = p if p % 10 == 9 else (p // 10) * 10 - 1
    upper = lower + 10
    pick = lower if p - lower <= upper - p else upper
    lo, hi = int(minimum * 100), int(maximum * 100)
    if pick > hi:
        pick = lower if lower >= lo else p
    elif pick < lo:
        pick = upper if upper <= hi else p
    return Decimal(pick) / 100


@dataclass
class Proposal:
    price: Decimal
    base: Decimal
    contributions: list[dict] = field(default_factory=list)
    inputs: dict = field(default_factory=dict)

    @property
    def shap(self):
        """Contract shape: complete, sorted by absolute value, values in dollars."""
        return sorted(
            ({"feature": c["feature"], "value": float(c["value"])} for c in self.contributions),
            key=lambda c: abs(c["value"]),
            reverse=True,
        )

    @property
    def top(self):
        return self.shap[0] if self.shap else {"feature": "rounding", "value": 0.0}


class RulePolicy:
    version = VERSION

    def __init__(self, damping=0.0):
        self.damping = min(0.8, max(0.0, float(damping)))

    def propose(
        self,
        state,
        *,
        cost,
        minimum,
        maximum,
        forecast_daily=None,
        dead_stock_risk=None,
        season=1.0,
    ):
        base = cents(state["current_price"])
        minimum, maximum = cents(minimum), cents(maximum)
        if minimum > maximum:
            minimum, maximum = maximum, minimum
        history = [float(x) for x in (state.get("sales_history") or []) if x is not None]
        baseline = fmean(history[-28:]) if history else None
        forecast = (
            float(forecast_daily)
            if forecast_daily is not None
            else (fmean(history[-7:]) if history else None)
        )
        if baseline is None:
            baseline = forecast if forecast else 1.0
        if forecast is None:
            forecast = baseline
        units = float(state.get("units_on_hand") or 0)
        competitor = cents(state.get("competitor_price") or base)
        season = float(season or 1.0)
        risk = None if dead_stock_risk is None else min(1.0, max(0.0, float(dead_stock_risk)))
        days_of_supply = units / max(forecast, 0.1)

        pct = lambda share: base * Decimal(str(share))  # noqa: E731 - readability
        seasonal = clamp(base * Decimal(str((season - 1) * 0.5)), pct(0.10))
        competitive = clamp((competitor - base) * Decimal("0.25"), pct(0.05))
        ratio = forecast / baseline if baseline > 0 else 1.0
        demand = clamp(base * Decimal(str((ratio - 1) * 0.2)), pct(0.05))
        inventory = Decimal(0)
        if risk is not None:
            inventory -= base * Decimal(str(risk * 0.08))
        if days_of_supply < 7:
            inventory += base * Decimal(str(0.03 * (1 - days_of_supply / 7)))
        elif days_of_supply > 60:
            inventory -= pct(0.02)
        inventory = clamp(inventory, pct(0.08))

        scale = Decimal(str(1 - self.damping))
        signals = {
            "seasonality": cents(seasonal * scale),
            "competitor_price": cents(competitive * scale),
            "demand": cents(demand * scale),
            "inventory": cents(inventory * scale),
        }
        raw = base + sum(signals.values(), Decimal(0))
        clamped = min(max(raw, minimum), maximum)
        rounded = ends_in_nine(clamped, minimum, maximum)
        contributions = [{"feature": k, "value": v} for k, v in signals.items()]
        contributions.append({"feature": "owner_limits", "value": clamped - raw})
        contributions.append({"feature": "rounding", "value": rounded - clamped})
        assert base + sum(c["value"] for c in contributions) == rounded
        return Proposal(
            price=rounded,
            base=base,
            contributions=contributions,
            inputs={
                "competitor_price": float(competitor),
                "forecast_daily": round(forecast, 3),
                "baseline_daily": round(baseline, 3),
                "units_on_hand": units,
                "days_of_supply": round(days_of_supply, 1),
                "dead_stock_risk": risk,
                "season": season,
                "damping": self.damping,
                "minimum": float(minimum),
                "maximum": float(maximum),
            },
        )
