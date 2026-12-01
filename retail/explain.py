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
