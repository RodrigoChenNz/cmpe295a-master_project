"""Retail seasons and events, per category, from retail/data/calendar.json.

The same calendar drives the simulator's demand and the seasonality rule in the
pricing policy, so a Black Friday week really does sell more electronics and
the proposal says so. SHELFIQ_DEMO_DATE freezes the date for a booth demo.
"""

import json
import os
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path

PATH = Path(__file__).parent / "data" / "calendar.json"


@lru_cache
def events():
    return json.loads(PATH.read_text(encoding="utf-8"))["events"]


def today():
    override = os.getenv("SHELFIQ_DEMO_DATE", "").strip()
    return date.fromisoformat(override) if override else datetime.now(timezone.utc).date()


def _in_range(day, start, end):
    md = (day.month, day.day)
    s = tuple(int(x) for x in start.split("-"))
    e = tuple(int(x) for x in end.split("-"))
    return s <= md <= e if s <= e else md >= s or md <= e


def active(category=None, day=None):
    """Events in effect on `day` (default today) for a category, or all categories."""
    day = day or today()
    return [
        ev
        for ev in events()
        if _in_range(day, ev["start"], ev["end"])
        and (category is None or "*" in ev["categories"] or category in ev["categories"])
    ]


def season_factor(category, day=None):
    """(demand multiplier, event names). Multipliers combine and stay within 0.7 to 1.6."""
    factor = 1.0
    names = []
    for ev in active(category, day):
        factor *= float(ev["demand"])
        names.append(ev["name"])
    return round(min(1.6, max(0.7, factor)), 3), names
