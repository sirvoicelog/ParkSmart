"""sim.py: turn "where / when" into parking suggestions.

    fetch(location, when)
        1. geocode `location`                          (geocache.geocode_address, one live call)
        2. find the 3 nearest lots                     (geocache.nearest_lots, local, no API call)
        3. per lot, gather the inputs:
             history   7 quarters of peak occupancy    (validated_data.csv)
             realtime  ask the lot's board over HTTP   (sensors.fetch_reading_by_park_num)
        4. hand each lot's inputs to calculate()       <- the empty function, fill this in
        5. return a list of LotRecommendation, best first

Try it:
    python3 sim.py "20 Charles St E"
    python3 sim.py "20 Charles St E" --time "2026-12-05 17:30" -n 3
    python3 sim.py "43.6685,-79.3850"                  # coordinates skip the geocoding call
"""
from __future__ import annotations

import argparse
import csv
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import geocache
import sensors
from data_structs import AddressStruct, DEFAULT_COLUMNS
from geocache import GeoEntry

BASE_DIR = Path(__file__).resolve().parent
VALIDATED_CSV = BASE_DIR / "validated_data.csv"

try:
    LOCAL_TZ = ZoneInfo("America/Toronto")
except ZoneInfoNotFoundError:  # e.g. Windows without the tzdata package
    LOCAL_TZ = datetime.now().astimezone().tzinfo

# A place the caller can name: text, an AddressStruct, or (lat, lon).
Location = str | AddressStruct | tuple[float, float]


# --------------------------------------------------------------------------
# Historical data
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class HistoryRecord:
    year: int
    quarter: int                 # 1-4
    total_spaces: int | None
    peak_pct: int | None         # "Average Daily Peak Occupancy %"; None = missing/invalid in source


@dataclass(frozen=True)
class LotHistory:
    park_num: int
    records: tuple[HistoryRecord, ...]   # oldest -> newest (7 quarters: 2025 Q1 .. 2026 Q3)

    @property
    def capacity(self) -> int | None:
        """Most recent known capacity (it occasionally changes between quarters)."""
        for r in reversed(self.records):
            if r.total_spaces is not None:
                return r.total_spaces
        return None

    @property
    def valid_records(self) -> tuple[HistoryRecord, ...]:
        return tuple(r for r in self.records if r.peak_pct is not None)

    @property
    def mean_peak_pct(self) -> float | None:
        vals = [r.peak_pct for r in self.valid_records]
        return sum(vals) / len(vals) if vals else None

    def for_quarter(self, quarter: int) -> tuple[HistoryRecord, ...]:
        """Same quarter in other years (seasonality), valid records only."""
        return tuple(r for r in self.valid_records if r.quarter == quarter)


def _to_int(text: str | None) -> int | None:
    text = (text or "").strip()
    return int(text) if text.lstrip("-").isdigit() else None


def load_history(path: Path | None = None) -> dict[int, LotHistory]:
    """Read validated_data.csv into {park_num: LotHistory}."""
    path = path or VALIDATED_CSV
    by_lot: dict[int, list[HistoryRecord]] = {}
    with path.open(encoding="utf-8", newline="") as f:
        for raw in csv.reader(f):
            if not raw:
                continue
            row = dict(zip(DEFAULT_COLUMNS, raw))
            park, year, quarter = (_to_int(row.get(k)) for k in ("Car Park Number", "Year", "Quarter"))
            if park is None or year is None or quarter is None or not 1 <= quarter <= 4:
                continue
            by_lot.setdefault(park, []).append(HistoryRecord(
                year=year,
                quarter=quarter,
                total_spaces=_to_int(row.get("Total Available Spaces")),
                peak_pct=_to_int(row.get("Average Daily Peak Occupancy %")),
            ))
    return {p: LotHistory(p, tuple(sorted(recs, key=lambda r: (r.year, r.quarter)))) for p, recs in by_lot.items()}


# --------------------------------------------------------------------------
# Realtime data
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class RealtimeData:
    sensor_expected: bool                                  # does this lot have a board at all?
    reading: sensors.SensorReading | None = None           # None if no sensor, or it didn't answer
    flow_per_min: tuple[float, float] | None = None        # observed (arrivals, departures) per minute

    @property
    def available(self) -> bool:
        return self.reading is not None


def fetch_realtime(park_num: int) -> RealtimeData:
    """Ask the lot's board right now. Never raises; a dead or missing board just yields no reading."""
    if not sensors.has_sensor(park_num):
        return RealtimeData(sensor_expected=False)
    reading = sensors.fetch_reading_by_park_num(park_num)
    flow = sensors.get_flow_per_min(reading.lot_id) if reading else None
    return RealtimeData(sensor_expected=True, reading=reading, flow_per_min=flow)


# --------------------------------------------------------------------------
# What calculate() receives and returns
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class LotContext:
    """Everything known about one candidate lot for one request."""
    lot: GeoEntry                      # park_num, address, lat, lon, spaces (capacity from CSV)
    distance_m: float                  # straight-line, origin -> lot
    history: LotHistory | None
    realtime: RealtimeData
    origin: tuple[float, float]        # (lat, lon) the request was about
    when: datetime                     # the time the person wants to park (tz-aware)
    now: datetime                      # when the request was made (tz-aware)

    @property
    def horizon_min(self) -> float:
        """Minutes from now until `when`. Negative = asking about the past."""
        return (self.when - self.now).total_seconds() / 60.0

    @property
    def quarter(self) -> int:
        return (self.when.month - 1) // 3 + 1


@dataclass
class LotRecommendation:
    # Facts, filled in for you:
    park_num: int
    address: str
    lat: float
    lon: float
    distance_m: float
    total_spaces: int | None
    when: datetime
    source: Literal["live_sensor", "blended", "historical"] = "historical"
    data_age_s: float | None = None        # age of the live reading used, if any
    # Computed, left as None / UNKNOWN until calculate() is implemented:
    eta_min: float | None = None           # drive time to the lot
    est_free_now: int | None = None
    est_free_at_arrival: int | None = None
    p_space_available: float | None = None  # 0-1, chance of at least one free space on arrival
    confidence: float | None = None         # 0-1, how far to trust the estimate
    trend: Literal["filling", "steady", "emptying"] | None = None
    status: Literal["GREEN", "AMBER", "RED", "UNKNOWN"] = "UNKNOWN"   # LED colour
    score: float | None = None              # expected minutes lost; lower is better
    reason: str = ""


def calculate(ctx: LotContext) -> LotRecommendation:
    """EMPTY: turn one lot's inputs into a suggestion.

    Inputs on ctx:
        ctx.history                  past quarters (peak %, capacity)
        ctx.history.for_quarter(ctx.quarter)   same season in other years
        ctx.realtime.reading         live occupied/capacity/last entry+exit, or None
        ctx.realtime.flow_per_min    observed (arrivals, departures) per minute, or None
        ctx.distance_m, ctx.when, ctx.now, ctx.horizon_min

    To fill in on the returned LotRecommendation: eta_min, est_free_now, est_free_at_arrival,
    p_space_available, confidence, trend, status, score, reason, and `source`.
    """
    reading = ctx.realtime.reading
    return LotRecommendation(
        park_num=ctx.lot.park_num,
        address=ctx.lot.address,
        lat=ctx.lot.lat,
        lon=ctx.lot.lon,
        distance_m=ctx.distance_m,
        total_spaces=ctx.lot.spaces,
        when=ctx.when,
        source="live_sensor" if reading else "historical",
        data_age_s=reading.age_s(ctx.now.timestamp()) if reading else None,
        reason="not calculated yet",
    )


# --------------------------------------------------------------------------
# The request
# --------------------------------------------------------------------------
def _aware(dt: datetime) -> datetime:
    return dt.replace(tzinfo=LOCAL_TZ) if dt.tzinfo is None else dt.astimezone(LOCAL_TZ)


def resolve_location(location: Location, *, backend: str | None = None) -> tuple[float, float]:
    if isinstance(location, tuple):
        return float(location[0]), float(location[1])
    return geocache.geocode_address(location, backend=backend)


def build_contexts(location: Location, when: datetime | None = None, *, n: int = 3,
                   backend: str | None = None) -> list[LotContext]:
    """Steps 1-3: locate, find the n nearest lots, gather history + realtime for each."""
    now = datetime.now(LOCAL_TZ)
    when = now if when is None else _aware(when)

    lots = geocache.load_geocache()
    if not lots:
        raise RuntimeError("geocache.json is missing or empty. Run: python3 geocache.py --backend nominatim")

    origin = resolve_location(location, backend=backend)
    nearest = geocache.nearest_lots(origin[0], origin[1], n, cache=lots)
    history = load_history()

    with ThreadPoolExecutor(max_workers=max(len(nearest), 1)) as pool:   # boards are polled in parallel
        live = list(pool.map(lambda t: fetch_realtime(t[0].park_num), nearest))

    return [
        LotContext(lot=g, distance_m=d, history=history.get(g.park_num), realtime=rt,
                   origin=origin, when=when, now=now)
        for (g, d), rt in zip(nearest, live)
    ]


def fetch(location: Location, when: datetime | None = None, *, n: int = 3,
          backend: str | None = None) -> list[LotRecommendation]:
    """The whole pipeline. Returns up to n suggestions, best first.

    Until calculate() fills in `score`, the order is simply nearest first.
    """
    recs = [calculate(c) for c in build_contexts(location, when, n=n, backend=backend)]
    return sorted(recs, key=lambda r: (r.score is None, r.score if r.score is not None else 0.0, r.distance_m))


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------
_COORDS = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")


def _describe_inputs(ctx: LotContext) -> list[str]:
    h = ctx.history
    if h is None:
        hist = "no history"
    else:
        same = h.for_quarter(ctx.quarter)
        mean = h.mean_peak_pct
        hist = (f"{len(h.valid_records)}/{len(h.records)} usable quarters, mean peak "
                f"{'n/a' if mean is None else f'{mean:.0f}%'}, {len(same)} in Q{ctx.quarter}")
    rt = ctx.realtime
    if rt.reading:
        r = rt.reading
        live = f"{r.occupied}/{r.capacity} full ({r.occupancy_pct:.0f}%), {r.age_s():.0f}s old"
        if rt.flow_per_min:
            live += f", +{rt.flow_per_min[0]:.1f}/-{rt.flow_per_min[1]:.1f} cars/min"
    else:
        live = "sensor not responding" if rt.sensor_expected else "no sensor at this lot"
    return [f"history : {hist}", f"realtime: {live}"]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("location", help='address ("20 Charles St E") or coordinates ("43.6685,-79.3850")')
    ap.add_argument("--time", help='when you want to park, e.g. "2026-12-05 17:30" (default: now, Toronto time)')
    ap.add_argument("-n", type=int, default=3, help="how many lots (default 3)")
    ap.add_argument("--backend", choices=geocache.BACKENDS, default=None, help="geocoder for the address")
    args = ap.parse_args()

    m = _COORDS.match(args.location)
    location: Location = (float(m.group(1)), float(m.group(2))) if m else args.location
    try:
        when = datetime.fromisoformat(args.time) if args.time else None
    except ValueError:
        ap.error(f'--time {args.time!r} not understood; use e.g. "2026-12-05 17:30"')

    contexts = build_contexts(location, when, n=args.n, backend=args.backend)
    ctx0 = contexts[0]
    print(f"Origin ({ctx0.origin[0]:.4f}, {ctx0.origin[1]:.4f}), parking at "
          f"{ctx0.when:%a %Y-%m-%d %H:%M} ({ctx0.horizon_min:+.0f} min from now)\n")
    for i, ctx in enumerate(contexts, 1):
        rec = calculate(ctx)
        print(f"{i}. CP{ctx.lot.park_num}  {ctx.distance_m:.0f} m  {ctx.lot.address}  ({ctx.lot.spaces} spaces)")
        for line in _describe_inputs(ctx):
            print(f"     {line}")
        print(f"     result  : status={rec.status} score={rec.score} source={rec.source}  ({rec.reason})")


if __name__ == "__main__":
    main()