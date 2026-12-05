"""daily_curve.py: the one shared time-of-day occupancy shape.

Used by sim.calculate() (historical estimate) and fakesensor.py (fake live data),
so the two can never disagree about how full a lot "should" be at a given time.

The CSV only has one number per lot per quarter: the average DAILY PEAK %. This turns
it into a value for any minute of the day: peak % x shape(hour) x weekend factor.
Generic for every lot until lots get types (commuter, shopping, downtown, community).
"""
from __future__ import annotations

from datetime import datetime

DEFAULT_PEAK_PCT = 50.0       # a lot with no usable history
WEEKEND_FACTOR = 0.85

# (hour of day, share of the daily peak)
DAILY_SHAPE: list[tuple[float, float]] = [
    (0, 0.10), (5, 0.08), (7, 0.25), (9, 0.75), (12, 0.95),
    (14, 1.00), (17, 0.85), (19, 0.55), (22, 0.25), (24, 0.10),
]


def shape(hour: float) -> float:
    for (h0, v0), (h1, v1) in zip(DAILY_SHAPE, DAILY_SHAPE[1:]):
        if h0 <= hour <= h1:
            return v0 + (v1 - v0) * (hour - h0) / (h1 - h0)
    return DAILY_SHAPE[-1][1]


def peak_fraction(history, quarter: int) -> float:
    """Average daily peak (0-1) for a quarter: same quarter in other years, else all usable quarters."""
    if history is not None:
        vals = [r.peak_pct for r in history.for_quarter(quarter)] or [r.peak_pct for r in history.valid_records]
        if vals:
            return sum(vals) / len(vals) / 100.0
    return DEFAULT_PEAK_PCT / 100.0


def occupancy_fraction(peak_frac: float, when: datetime) -> float:
    """Expected occupancy 0-1 at `when` (a datetime already in local time)."""
    hour = when.hour + when.minute / 60.0
    return peak_frac * shape(hour) * (WEEKEND_FACTOR if when.weekday() >= 5 else 1.0)