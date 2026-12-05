"""sim.py: turn "where / when" into parking suggestions.

    fetch(location, when)
        1. geocode `location`                          (geocache.geocode_address, one live call)
        2. find the 3 nearest lots                     (geocache.nearest_lots, local, no API call)
        3. per lot, gather the inputs:
             history   7 quarters of peak occupancy    (validated_data.csv)
             realtime  ask the lot's board over HTTP   (sensors.fetch_reading_by_park_num)
        4. hand each lot's inputs to calculate()
        5. return a list of LotRecommendation, best first

Try it (from the folder that contains server/):
    python3 -m server.sim "20 Charles St E"
    python3 -m server.sim "20 Charles St E" --time "2026-12-05 17:30" -n 3
    python3 -m server.sim "43.6685,-79.3850"           # coordinates skip the geocoding call
"""
from __future__ import annotations

import argparse
import csv
import math
import re
import statistics
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import server.geocache as geocache
import server.sensors as sensors
from server.daily_curve import occupancy_fraction, peak_fraction
from server.data_structs import AddressStruct, DEFAULT_COLUMNS
from server.geocache import GeoEntry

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
    if sensors.ensure_node(park_num) is None:        # makes a simulated sensor on demand for lots with no board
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
    when_given: bool = False           # True if the client sent an arrival time; it is then used as is
    start: tuple[float, float] | None = None   # where the driver is starting from (optional); `origin` is the destination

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
    # Door-to-door breakdown (minutes): drive to the lot + search for a space + walk to the destination.
    walk_min: float | None = None
    walk_m: float | None = None             # walking distance, lot -> destination
    search_min: float | None = None         # expected time finding a space (circling, plus the cost of finding the lot full)
    total_min: float | None = None          # eta_min + search_min + walk_min
    drive_assumed: bool = False             # True when no start point was given and eta_min is the default guess
    tradeoff: str = ""                      # set on the winner: how it compares with the lot closest to the destination


# Tunables -----------------------------------------------------------------
DRIVE_KMH = 20.0                 # downtown average speed
DETOUR_FACTOR = 1.3              # road distance / straight-line distance
DEFAULT_DRIVE_MIN = 10.0         # drive time when the client gave no start point (equal for every lot, so it never changes the ranking)
WALK_KMH = 4.8                   # walking speed, lot -> destination
WALK_DETOUR = 1.25               # walking route / straight-line distance
WALK_WEIGHT = 1.0                # how many minutes of driving/searching one minute of walking is worth (raise it for people who hate walking)
LIVE_TAU_MIN = 90.0              # live weight = exp(-(horizon / tau)^2): 0.97 at 15 min, 0.64 at 1 h, 0.37 at 90 min, 0.02 at 3 h
DEGRADED_LIVE_FACTOR = 0.5       # a board reporting "degraded" counts half
FLOW_WINDOW_MIN = 15.0           # observed arrival/departure rates are trusted this far ahead
FLOW_TRUST = 0.5                 # observed net flow is noisy: use half of it, half of the daily curve
LIVE_SOURCE_W = 0.75             # weight >= this -> source "live_sensor"; below MIN_BLEND_W -> "historical"
MIN_BLEND_W = 0.10

# "Full" really means "nearly full": the last few spaces are blocked, reserved, or hard to find.
RESERVE_MIN_SPACES = 2           # never count the last 2 spaces ...
RESERVE_FRACTION = 0.04          # ... or the last 4% of a big lot (whichever is more)

# How wrong can an estimate be? (used to turn "expected cars" into a probability)
HIST_REL_NOISE = 0.15            # day-to-day wobble of a lot, as a fraction of its expected cars
HIST_MAX_CV = 0.40               # cap on the extra spread measured from the lot's own quarters
LIVE_MIN_SIGMA = 1.5             # even a live count is only good to +/- a couple of cars
LIVE_SIGMA_FRACTION = 0.03       # ... or 3% of capacity, whichever is more
LIVE_SIGMA_PER_SQRT_MIN = 0.5    # more cars of uncertainty the further ahead we look

GREEN_P, AMBER_P = 0.85, 0.50    # p_space_available thresholds for the LED colour
TREND_BAND = 0.03                # change in occupancy (fraction of capacity) before "filling"/"emptying"

# Score = expected minutes lost (lower is better)
SEARCH_PENALTY_MIN = 12.0        # minutes lost if the lot turns out to be full (circle, go elsewhere)
CRUISE_K = 8.0                   # minutes spent hunting for a space ~ CRUISE_K / usable free spaces ...
CRUISE_MAX_MIN = 8.0             # ... but never more than this
UNSURE_PENALTY_MIN = 2.0         # small penalty for low confidence, so a trusted lot wins a tie


def _normal_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def _reserved_spaces(capacity: int) -> int:
    """Spaces we don't count as available (the last few are never really free)."""
    return min(max(RESERVE_MIN_SPACES, round(capacity * RESERVE_FRACTION)), capacity - 1)


def _history_spread(hist: LotHistory | None) -> float:
    """How much this lot's peak % changes from quarter to quarter, as a fraction of its mean (0 = never)."""
    if hist is None or len(hist.valid_records) < 3:
        return 0.0
    values = [r.peak_pct for r in hist.valid_records]
    mean = sum(values) / len(values)
    if mean <= 0:
        return 0.0
    return min(statistics.pstdev(values) / mean, HIST_MAX_CV)


def _history_sigma(expected_cars: float, spread: float) -> float:
    """+/- cars when all we have is the historical average."""
    relative = math.sqrt(HIST_REL_NOISE ** 2 + spread ** 2)
    return max(1.5, expected_cars * relative + 0.5 * math.sqrt(max(expected_cars, 0.0)))


def _live_sigma(capacity: int, minutes_ahead: float) -> float:
    """+/- cars when we have a fresh live count (grows the further ahead we look)."""
    return max(LIVE_MIN_SIGMA, LIVE_SIGMA_FRACTION * capacity) + LIVE_SIGMA_PER_SQRT_MIN * math.sqrt(minutes_ahead)


def calculate(ctx: LotContext) -> LotRecommendation:
    """Turn one lot's inputs into a suggestion.

    Steps:
      1. Work out the drive time and the moment the car actually arrives.
      2. Estimate cars in the lot at arrival two ways:
           history = quarterly peak x time-of-day curve
           live    = the sensor's count now + the expected change until arrival
         A fresh reading is precise about *now*, so the live number gets weight
         exp(-(minutes_ahead / LIVE_TAU_MIN)^2); a far-off time is effectively historical.
      3. Turn "expected cars +/- uncertainty" into the chance of a usable space.
         The last few spaces don't count (see RESERVE_*), so a 95%-full lot is not "green".
      4. Score = drive time + time spent hunting + the expected cost of finding it full.
    """
    lot, hist, reading = ctx.lot, ctx.history, ctx.realtime.reading

    # --- capacity: a board's own count beats the CSV ----------------------------------
    live_ok = reading is not None and reading.is_fresh(ctx.now.timestamp())
    capacity = (reading.capacity if reading else None) or lot.spaces or (hist.capacity if hist else None)
    if not capacity:
        return LotRecommendation(
            park_num=lot.park_num, address=lot.address, lat=lot.lat, lon=lot.lon,
            distance_m=ctx.distance_m, total_spaces=None, when=ctx.when,
            reason="no capacity known for this lot")
    reserved = _reserved_spaces(capacity)
    usable = capacity - reserved                     # spaces a driver can realistically get

    # --- 1. drive time and arrival ------------------------------------------------------
    drive_assumed = ctx.start is None
    if drive_assumed:
        eta_min = DEFAULT_DRIVE_MIN
    else:
        drive_m = geocache.haversine_m(ctx.start[0], ctx.start[1], lot.lat, lot.lon)
        eta_min = max(1.0, drive_m * DETOUR_FACTOR / 1000.0 / DRIVE_KMH * 60.0)
    walk_m = ctx.distance_m * WALK_DETOUR                          # distance_m = lot -> destination
    walk_min = max(0.5, walk_m / 1000.0 / WALK_KMH * 60.0)
    # A client-sent arrival time is used as is; with none, assume the person leaves now and drives.
    arrival = max(ctx.when, ctx.now) if ctx.when_given else ctx.now + timedelta(minutes=eta_min)
    h = max((arrival - ctx.now).total_seconds() / 60.0, 0.0)        # minutes until arrival

    # --- 2a. historical estimate --------------------------------------------------------
    def hist_occ(t: datetime) -> float:
        q = (t.month - 1) // 3 + 1
        return capacity * occupancy_fraction(peak_fraction(hist, q), t)

    have_hist = hist is not None and bool(hist.valid_records)
    hist_now = hist_occ(ctx.now)
    hist_arrival = hist_occ(arrival)
    hist_sigma = _history_sigma(hist_arrival, _history_spread(hist))

    # --- 2b. live estimate (only if the sensor answered recently) ------------------------
    offset = 0.0
    if live_ok:
        occ_now = float(reading.occupied)
        near = min(h, FLOW_WINDOW_MIN)                               # minutes where observed flow is trusted
        curve_change = hist_occ(ctx.now + timedelta(minutes=near)) - hist_now
        flow = ctx.realtime.flow_per_min
        if flow is not None:
            observed_change = (flow[0] - flow[1]) * near
            delta = FLOW_TRUST * observed_change + (1.0 - FLOW_TRUST) * curve_change
        else:
            delta = curve_change
        if h > near:                                                 # after that, follow the daily curve
            delta += hist_arrival - hist_occ(ctx.now + timedelta(minutes=near))
        live_arrival = min(max(occ_now + delta, 0.0), float(capacity))
        offset = live_arrival - occ_now

        w = math.exp(-(h / LIVE_TAU_MIN) ** 2)          # stays near 1 for a short drive, then drops off
        if reading.status == "degraded":
            w *= DEGRADED_LIVE_FACTOR
        occ_arrival = w * live_arrival + (1.0 - w) * hist_arrival
        # Variances mix, not sigmas: a half-live estimate is not half as unsure as pure history.
        sigma = math.sqrt(w * _live_sigma(capacity, h) ** 2 + (1.0 - w) * hist_sigma ** 2)
        source = "live_sensor" if w >= LIVE_SOURCE_W else "blended" if w >= MIN_BLEND_W else "historical"
        data_age = max(reading.age_s(ctx.now.timestamp()), 0.0)
    else:
        occ_now, occ_arrival, w, sigma = hist_now, hist_arrival, 0.0, hist_sigma
        source, data_age = "historical", None

    occ_arrival = min(max(occ_arrival, 0.0), float(capacity))
    est_free_now = max(round(capacity - occ_now), 0)
    est_free_at_arrival = max(round(capacity - occ_arrival), 0)

    # --- 3. chance of a usable space, trend, confidence ----------------------------------
    p_space = _normal_cdf((usable - 0.5 - occ_arrival) / sigma)
    usable_free = max(usable - occ_arrival, 0.0)                    # expected usable spaces left

    # Trend = what is happening around the time we arrive. Soon: compare with the count now.
    # Far ahead "now" is irrelevant, so look at the daily curve half an hour either side of arrival.
    if h <= FLOW_WINDOW_MIN:
        change = (occ_arrival - occ_now) / capacity
    else:
        change = (hist_occ(arrival + timedelta(minutes=30)) - hist_occ(arrival - timedelta(minutes=30))) / capacity
    trend = "filling" if change > TREND_BAND else "emptying" if change < -TREND_BAND else "steady"

    # Confidence: live data is worth more, and a small sigma relative to the lot is worth more.
    hist_conf = 0.15 if not have_hist else min(0.25 + 0.04 * len(hist.valid_records), 0.55)
    hist_conf *= 1.0 - min(_history_spread(hist), 0.3)              # a lot that swings a lot is less predictable
    confidence = w * 0.95 + (1.0 - w) * hist_conf

    if not live_ok and not have_hist:
        status: Literal["GREEN", "AMBER", "RED", "UNKNOWN"] = "UNKNOWN"
    else:
        status = "GREEN" if p_space >= GREEN_P else "AMBER" if p_space >= AMBER_P else "RED"

    # --- 4. score: expected minutes lost --------------------------------------------------
    cruise_min = min(CRUISE_MAX_MIN, CRUISE_K / max(usable_free, 1.0))
    search_min = cruise_min + (1.0 - p_space) * SEARCH_PENALTY_MIN   # circling + expected cost of finding it full
    score = eta_min + search_min + WALK_WEIGHT * walk_min + (1.0 - confidence) * UNSURE_PENALTY_MIN
    if not live_ok and not have_hist:
        score += SEARCH_PENALTY_MIN        # knowing nothing about a lot is a gamble: rank it last

    # --- why ---------------------------------------------------------------------------
    if live_ok and w >= MIN_BLEND_W:
        reason = (f"live {reading.occupied}/{capacity} full ({data_age:.0f}s old), expected {offset:+.0f} cars "
                  f"by arrival in {h:.0f} min, {w:.0%} weight on live")
    elif live_ok:
        reason = f"arrival is {h / 60:.0f} h away, too far for the live count to matter; using history"
    elif reading is not None:
        reason = "sensor reading is stale or offline; using history"
    elif ctx.realtime.sensor_expected:
        reason = "sensor not responding; using history"
    else:
        reason = "no sensor at this lot; using history"
    if not have_hist and not live_ok:
        reason = "no history or live data for this lot"
    else:
        reason += (f"; ~{usable_free:.0f} usable spaces left at arrival (+/-{sigma:.0f}); "
                   f"search ~{search_min:.0f} min, walk {walk_min:.0f} min")

    return LotRecommendation(
        park_num=lot.park_num, address=lot.address, lat=lot.lat, lon=lot.lon,
        distance_m=ctx.distance_m, total_spaces=capacity, when=ctx.when,
        source=source, data_age_s=data_age,
        eta_min=round(eta_min, 1), est_free_now=est_free_now, est_free_at_arrival=est_free_at_arrival,
        p_space_available=round(p_space, 3), confidence=round(confidence, 2), trend=trend,
        status=status, score=round(score, 1), reason=reason,
        walk_min=round(walk_min, 1), walk_m=round(walk_m), search_min=round(search_min, 1),
        total_min=round(eta_min + search_min + walk_min, 1), drive_assumed=drive_assumed)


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
                   backend: str | None = None, start: tuple[float, float] | None = None) -> list[LotContext]:
    """Steps 1-3: locate, find the n nearest lots, gather history + realtime for each."""
    now = datetime.now(LOCAL_TZ)
    given = when is not None
    when = now if when is None else _aware(when)

    lots = geocache.load_geocache()
    if not lots:
        raise RuntimeError("geocache.json is missing or empty. Run: python3 -m server.geocache --backend nominatim")

    origin = resolve_location(location, backend=backend)
    nearest = geocache.nearest_lots(origin[0], origin[1], n, cache=lots)
    history = load_history()

    with ThreadPoolExecutor(max_workers=max(len(nearest), 1)) as pool:   # boards are polled in parallel
        live = list(pool.map(lambda t: fetch_realtime(t[0].park_num), nearest))

    return [
        LotContext(lot=g, distance_m=d, history=history.get(g.park_num), realtime=rt,
                   origin=origin, when=when, now=now, when_given=given, start=start)
        for (g, d), rt in zip(nearest, live)
    ]


def build_lot_context(park_num: int, when: datetime | None = None) -> LotContext | None:
    """Context for one specific lot (no location search), e.g. a board asking for its own LED colour."""
    g = geocache.load_geocache().get(park_num)
    if g is None:
        return None
    now = datetime.now(LOCAL_TZ)
    return LotContext(lot=g, distance_m=0.0, history=load_history().get(park_num),
                      realtime=fetch_realtime(park_num), origin=(g.lat, g.lon),
                      when=now if when is None else _aware(when), now=now, when_given=when is not None)


def fetch(location: Location, when: datetime | None = None, *, n: int = 3,
          backend: str | None = None, start: tuple[float, float] | None = None) -> list[LotRecommendation]:
    """The whole pipeline. Returns up to n suggestions, best first.

    Until calculate() fills in `score`, the order is simply nearest first.
    """
    recs = [calculate(c) for c in build_contexts(location, when, n=n, backend=backend, start=start)]
    recs.sort(key=lambda r: (r.score is None, r.score if r.score is not None else 0.0, r.distance_m))
    _explain_tradeoff(recs)
    return recs


def _explain_tradeoff(recs: list[LotRecommendation]) -> None:
    """On the winner, say what it gives up in walking and what it gains in searching vs the closest lot."""
    scored = [r for r in recs if r.walk_min is not None and r.search_min is not None]
    if len(scored) < 2 or scored[0] is not recs[0]:
        return
    best, near = scored[0], min(scored, key=lambda r: r.walk_min)
    if near is best:
        best.tradeoff = "Also the closest lot to your destination, so no walking trade-off."
        return
    dw, ds = best.walk_min - near.walk_min, best.search_min - near.search_min
    best.tradeoff = (f"Compared with CP{near.park_num}, the closest lot: walk {dw:+.0f} min, "
                     f"search {ds:+.0f} min, drive {best.eta_min - near.eta_min:+.0f} min.")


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
        print(f"     result  : {rec.status} score={rec.score} eta={rec.eta_min}min  free now={rec.est_free_now} "
              f"at arrival={rec.est_free_at_arrival}  p={rec.p_space_available} conf={rec.confidence} "
              f"{rec.trend} [{rec.source}]")
        print(f"     why     : {rec.reason}")


if __name__ == "__main__":
    main()