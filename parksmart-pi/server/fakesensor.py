"""fakesensor.py: a stand-in for a lot's board, no hardware needed.

Give it a lot number and a time; it returns exactly what a real board's
GET /status returns (see sensors.EXAMPLE_PAYLOAD):

    {"seq", "occupied", "capacity", "entries_total", "exits_total",
     "last_entry_ago_s", "last_exit_ago_s", "uptime_s", "status"}

It is deterministic: the same (lot, time) always gives the same answer, and
entries_total - exits_total == occupied, so flow rates computed from two polls
are consistent. The numbers are shaped from the lot's own history: the peak of
the daily curve (daily_curve.py) is that lot's average daily peak % for the quarter of `when`.

Use it from code:
    import server.fakesensor as fakesensor
    fakesensor.fake_status(5, datetime(2026, 12, 5, 17, 30))   # the JSON dict
    fakesensor.fake_reading(5, datetime(2026, 12, 5, 17, 30))  # a sensors.SensorReading

Or from the command line (from the folder that contains server/):
    python3 -m server.fakesensor 5 "2026-12-05 17:30"
    python3 -m server.fakesensor 5                    # now
    python3 -m server.fakesensor 5 "2026-12-05 17:30" --reading

sensors.py calls fake_status() for any lot listed in LOCALLY_FAKE_SENSORS, or any
node whose host is "fake".
"""
from __future__ import annotations

import argparse
import json
import math
import random
import threading
import zlib
from datetime import datetime, timedelta
from functools import lru_cache
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import server.geocache as geocache
from server.daily_curve import occupancy_fraction, peak_fraction

try:
    LOCAL_TZ = ZoneInfo("America/Toronto")
except ZoneInfoNotFoundError:
    LOCAL_TZ = datetime.now().astimezone().tzinfo

DEFAULT_CAPACITY = 100
TURNOVER_PER_MIN = 0.01       # fraction of parked cars that swap each minute, on top of net change
NOISE_FRACTION = 0.02         # smooth wobble, +/- this fraction of capacity, quietest when nearly empty or full
NOISE_BLOCK_MIN = 15          # a new random target every 15 min, linearly interpolated (no jumps)
DAY_VARIATION = 0.08          # each day runs up to +/-8% busier or quieter than the average day

def _aware(when: datetime | None) -> datetime:
    if when is None:
        return datetime.now(LOCAL_TZ)
    return when.replace(tzinfo=LOCAL_TZ) if when.tzinfo is None else when.astimezone(LOCAL_TZ)


def _rng(park_num: int, *parts: Any) -> random.Random:
    return random.Random(zlib.crc32(f"{park_num}|{'|'.join(map(str, parts))}".encode()))


@lru_cache(maxsize=None)
def _lot_params(park_num: int, quarter: int) -> tuple[int, float]:
    """(capacity, peak fraction 0-1) for this lot in this quarter, from history."""
    import server.sim as sim                                   # lazy: sim imports sensors imports us

    capacity = None
    entry = geocache.load_geocache().get(park_num)
    if entry and entry.spaces:
        capacity = entry.spaces
    hist = sim.load_history().get(park_num)
    if hist:
        capacity = capacity or hist.capacity
    return int(capacity or DEFAULT_CAPACITY), peak_fraction(hist, quarter)


def _smooth_noise(park_num: int, when: datetime) -> float:
    """Noise in [-1, 1] that drifts smoothly: random values every NOISE_BLOCK_MIN minutes, interpolated."""
    t = when.timestamp() / (NOISE_BLOCK_MIN * 60)
    i = math.floor(t)
    a = _rng(park_num, "n", i).uniform(-1, 1)
    b = _rng(park_num, "n", i + 1).uniform(-1, 1)
    return a + (b - a) * (t - i)


def occupancy_at(park_num: int, when: datetime | None = None) -> int:
    """Cars inside this lot at `when`: weekday/weekend curve x this day's busyness + smooth noise, within 0..capacity."""
    when = _aware(when)
    capacity, peak = _lot_params(park_num, (when.month - 1) // 3 + 1)
    day = _rng(park_num, "day", when.date()).uniform(-DAY_VARIATION, DAY_VARIATION)
    base = min(max(occupancy_fraction(peak, when) * (1 + day), 0.0), 1.0)
    amp = NOISE_FRACTION * 2 * math.sqrt(base * (1 - base))          # strict near empty/full, loosest mid-range
    frac = base + amp * _smooth_noise(park_num, when)
    return max(0, min(capacity, round(capacity * frac)))


# Counters are rebuilt minute by minute from midnight; remember how far we got so polling is cheap.
_state: dict[tuple[int, Any], tuple[int, int, int, float]] = {}      # (park, date) -> (minute, occupied, entries, rate_in)
_state_lock = threading.Lock()


def fake_status(park_num: int, when: datetime | None = None) -> dict[str, Any]:
    """The JSON a board at `park_num` would serve from GET /status at `when`."""
    when = _aware(when)
    capacity, _ = _lot_params(park_num, (when.month - 1) // 3 + 1)
    midnight = when.replace(hour=0, minute=0, second=0, microsecond=0)
    minutes_today = int((when - midnight).total_seconds() // 60)

    occ0 = occupancy_at(park_num, midnight)
    with _state_lock:
        m0, prev, entries, rate_in = _state.get((park_num, midnight.date()), (0, occ0, 0, 0.0))
        if m0 > minutes_today:                     # asked about an earlier time than we had reached: start over
            m0, prev, entries, rate_in = 0, occ0, 0, 0.0
        for m in range(m0 + 1, minutes_today + 1):
            cur = occupancy_at(park_num, midnight + timedelta(minutes=m))
            turn = _rng(park_num, "turn", midnight.date(), m).random() * 2 * TURNOVER_PER_MIN * cur
            rate_in = max(cur - prev, 0) + turn
            entries += round(rate_in)
            prev = cur
        _state[(park_num, midnight.date())] = (minutes_today, prev, entries, rate_in)
    occupied = prev
    entries_total = occ0 + entries                 # boards count the cars already inside at boot
    exits_total = entries_total - occupied

    rate_out = max(rate_in - (occupied - occ0) / max(minutes_today, 1), 0.0)
    rng = _rng(park_num, "ago", int(when.timestamp()))

    def _ago(rate_per_min: float) -> int | None:
        if rate_per_min < 0.02:
            return None
        return max(1, min(1800, int(rng.uniform(0, 2 * 60.0 / rate_per_min))))

    return {
        "seq": int(when.timestamp() // 5),
        "occupied": occupied,
        "capacity": capacity,
        "entries_total": entries_total,
        "exits_total": exits_total,
        "last_entry_ago_s": _ago(rate_in),
        "last_exit_ago_s": _ago(max(rate_out, rate_in * 0.8)),
        "uptime_s": int((when - midnight).total_seconds()),
        "status": "ok",
    }


def fake_reading(park_num: int, when: datetime | None = None, *, lot_id: str | None = None):
    """Same as fake_status() but already parsed into a sensors.SensorReading."""
    import server.sensors as sensors                               # lazy: sensors imports us

    when = _aware(when)
    if lot_id is None:
        lot_id = next((k for k, n in sensors.nodes().items() if n.park_num == park_num), f"fake_{park_num}")
    return sensors.parse_payload(lot_id, fake_status(park_num, when), now=when.timestamp())


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("park_num", type=int, help="Car Park Number, e.g. 5")
    ap.add_argument("time", nargs="?", help='e.g. "2026-12-05 17:30" (default: now, Toronto time)')
    ap.add_argument("--reading", action="store_true", help="print the parsed SensorReading instead of the raw JSON")
    args = ap.parse_args()
    try:
        when = datetime.fromisoformat(args.time) if args.time else None
    except ValueError:
        ap.error(f'time {args.time!r} not understood; use e.g. "2026-12-05 17:30"')
    if args.park_num not in geocache.load_geocache():
        ap.error(f"CP{args.park_num} is not in geocache.json")
    if args.reading:
        print(fake_reading(args.park_num, when))
    else:
        print(json.dumps(fake_status(args.park_num, when), indent=2))


if __name__ == "__main__":
    main()