"""Turn a rule proposal into the explanation message, a shelf tag and a sentence.

There is no model to interpret after the fact: `RulePolicy.propose` already
returns the contribution of every rule, and the base value plus those
contributions equals the proposed price exactly. This module only formats
that computation for the contract (`contracts/explain.schema.json`), the
16-character shelf label and the owner's review screen.
"""

from .pricing import RULES, VERSION

TAGS = {
    "seasonality": ("Season demand", "Off season"),
    "competitor_price": ("Competitor up", "Competitor down"),
    "demand": ("Demand up", "Demand down"),
    "inventory": ("Low stock", "Overstocked"),
    "owner_limits": ("Owner floor", "Owner ceiling"),
    "rounding": ("Price check", "Price check"),
}
LABELS = {
    "seasonality": "seasonality",
    "competitor_price": "competitor prices",
    "demand": "demand",
    "inventory": "inventory",
    "owner_limits": "the owner's limits",
    "rounding": "rounding to a 9",
}


def explanation(proposal, **extra):
    """The `explain` contract body, minus product and decision identifiers."""
    return {
        "base_value": float(proposal.base),
        "shap": proposal.shap,
        "method": "additive_rules",
        "target": "proposed_price_usd",
        **extra,
    }


def reason_tag(proposal):
    """At most 16 characters, from the largest contribution."""
    if proposal.price == proposal.base:
        return "No change"
    top = proposal.top
    up, down = TAGS[top["feature"]]
    return (up if top["value"] >= 0 else down)[:16]


def money(value):
    return f"{'+' if value >= 0 else '-'}${abs(value):.2f}"


PERISHABLE = {"Dairy", "Bakery", "Produce", "Seafood"}


def _phrase(feature, value, inputs, category, events):
    """What happened, in the words a store manager uses."""
    up = value > 0
    if feature == "demand":
        ratio = (inputs.get("forecast_daily") or 0) / max(inputs.get("baseline_daily") or 1, 1e-9)
        if up:
            return "demand spike" if ratio >= 1.25 else "demand rising"
        return "demand dropped" if ratio <= 0.8 else "demand slowing"
    if feature == "inventory":
        days = inputs.get("days_of_supply")
        risk = inputs.get("dead_stock_risk") or 0
        if up:
            return "almost out of stock" if days is not None and days < 3 else "low stock"
        if risk >= 0.5 and category in PERISHABLE:
            return "overstock, risk of spoiling"
        if risk >= 0.5:
            return "overstock"
        return "slow seller, excess stock" if days is not None and days > 60 else "excess stock"
    if feature == "competitor_price":
        return "competitors charge more" if up else "competitors undercut us"
    if feature == "seasonality":
        if events:
            return f"{events[0]} demand"
        return "seasonal demand" if up else "off season"
    if feature == "owner_limits":
        return "held at your floor" if up else "capped at your ceiling"
    return "rounded to a 9"


def headline(proposal, *, category=None, events=None):
    """One line a manager can scan in the queue (at most 60 characters):
    what happened and which way the price goes. The full computation stays in
    `rationale`; this is the sentence before it.

        Demand spike, price up
        Overstock, risk of spoiling, price cut
        Low stock and competitors charge more, price up
        No change needed
    """
    if proposal.price == proposal.base:
        return "No change needed"
    up = proposal.price > proposal.base
    movers = [c for c in proposal.shap if c["feature"] != "rounding" and abs(c["value"]) >= 0.005]
    signals = [c for c in movers if c["feature"] != "owner_limits"] or movers
    tail = ", price up" if up else ", price cut"
    if not signals:
        return ("Rounded to a 9" + tail)[:60]
    top = signals[0]
    phrases = [_phrase(top["feature"], top["value"], proposal.inputs, category, events)]
    second = signals[1] if len(signals) > 1 else None
    if second and abs(second["value"]) >= 0.5 * abs(top["value"]) and (second["value"] > 0) == (top["value"] > 0):
        phrases.append(_phrase(second["feature"], second["value"], proposal.inputs, category, events))
    text = " and ".join(phrases) + tail
    if len(text) > 60:
        text = phrases[0] + tail
    text = text[0].upper() + text[1:]
    return text[:60]


def rationale(proposal, *, version=VERSION, note=None):
    """One sentence the owner can read before deciding."""
    parts = [
        f"{LABELS[c['feature']]} {money(c['value'])}"
        for c in proposal.shap
        if c["value"] and c["feature"] in RULES
    ]
    body = ", ".join(parts[:3]) if parts else "no rule moved the price"
    text = (
        f"Rule-based proposal ({version}): {body}. "
        f"Base {proposal.base:.2f}, proposed {proposal.price:.2f}; the contributions add up to the proposed price."
    )
    if note:
        text += " " + note
    return text[:1000]
