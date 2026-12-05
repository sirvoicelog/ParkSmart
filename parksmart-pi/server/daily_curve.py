"""daily_curve.py: the one shared time-of-day occupancy shape.

Used by sim.calculate() (historical estimate) and fakesensor.py (fake live data),
so the two can never disagree about how full a lot "should" be at a given time.

The CSV only has one number per lot per quarter: the average DAILY PEAK %. This turns
it into a value for any minute of the day: peak % x shape(hour), with a separate weekday and weekend shape.
Generic for every lot until lots get types (commuter, shopping, downtown, community).
"""
from __future__ import annotations

from datetime import datetime

DEFAULT_PEAK_PCT = 50.0       # a lot with no usable history

# (hour of day, share of the daily peak). Keep these tables identical in
# esp-sensor/main/main.cpp so the board and the Pi agree about the *expected* shape.
# Weekday: commuter ramp from 7-9, busy through the working day, empties after 19:00.
WEEKDAY_SHAPE: list[tuple[float, float]] = [
    (0, 0.08), (5, 0.06), (7, 0.30), (9, 0.85), (12, 0.92),
    (14, 0.95), (17, 0.90), (19, 0.50), (22, 0.20), (24, 0.08),
]
# Weekend: slow start, builds through the afternoon (shopping, dining), lingers into the evening, lower peak.
WEEKEND_SHAPE: list[tuple[float, float]] = [
    (0, 0.12), (6, 0.08), (9, 0.20), (11, 0.55), (14, 0.80),
    (17, 0.75), (20, 0.60), (23, 0.30), (24, 0.12),
]


def shape(hour: float, weekend: bool = False) -> float:
    table = WEEKEND_SHAPE if weekend else WEEKDAY_SHAPE
    for (h0, v0), (h1, v1) in zip(table, table[1:]):
        if h0 <= hour <= h1:
            return v0 + (v1 - v0) * (hour - h0) / (h1 - h0)
    return table[-1][1]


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
    return peak_frac * shape(hour, weekend=when.weekday() >= 5)