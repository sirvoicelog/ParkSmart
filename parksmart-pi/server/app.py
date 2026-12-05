"""app.py: the HTTP server the React frontend and the lot boards talk to.

Run (on the Pi or your laptop), from the folder that CONTAINS server/ (the code imports
`server.geocache`, `server.sim`, ... so it must run as a module, not as `python3 server/app.py`):
    pip install -r server/requirements.txt
    python3 -m server.app                # http://0.0.0.0:5000
    PORT=8000 python3 -m server.app      # another port
Environment variables: see server/README.md.

Endpoints (all JSON):
    GET /api/health
    GET /api/suggestions?lat=43.6685&lon=-79.385&time=2026-12-05T17:30&n=3
        or ?address=20 Charles St E      (one live geocode; coordinates are faster)
        `time` = the client's estimated arrival time; leave it out for "leaving now".
    GET /api/lots                         every lot (for the map markers)
    GET /api/lots/<park_num>              one lot, with its kind (surface/underground) and levels
    GET /api/lots/<park_num>/forecast[?date=YYYY-MM-DD&step=60]   expected free spaces through a day
    GET /api/lots/<park_num>/history      7 quarters of peak occupancy (for the trend panel)
    GET /api/lots/<park_num>/led[?time=]  a board's own LED colour: {"status": "GREEN", ...}
"""
from __future__ import annotations

import dataclasses
import os
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Any

from flask import Flask, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException

import server.geocache as geocache
import server.sensors as sensors
import server.sim as sim
import server.lot_meta as lot_meta
import server.offline_places as offline_places
from server.daily_curve import occupancy_fraction, peak_fraction

app = Flask(__name__)


# --------------------------------------------------------------------------
# CORS: lets the React dev server (another origin/port) call us from the browser.
# Set PARKSMART_CORS_ORIGIN to your frontend's origin to lock it down; "*" is fine for a demo.
# --------------------------------------------------------------------------
@app.after_request
def add_cors(resp):
    resp.headers["Access-Control-Allow-Origin"] = os.getenv("PARKSMART_CORS_ORIGIN", "*")
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
    return resp


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message, self.status = message, status


@app.errorhandler(ApiError)
def handle_api_error(err: ApiError):
    return jsonify(error=err.message), err.status


@app.errorhandler(Exception)
def handle_unexpected(err: Exception):
    if isinstance(err, HTTPException):                    # 404, 405, ...: keep their status
        return jsonify(error=err.name.lower()), err.code
    app.logger.exception("unhandled error")
    return jsonify(error="internal error"), 500


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def _num(name: str, lo: float, hi: float) -> float:
    raw = request.args.get(name)
    try:
        val = float(raw)                                  # type: ignore[arg-type]
    except (TypeError, ValueError):
        raise ApiError(f"'{name}' is required and must be a number") from None
    if not lo <= val <= hi:
        raise ApiError(f"'{name}' must be between {lo} and {hi}")
    return val


def _time() -> datetime | None:
    raw = request.args.get("time")
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise ApiError("'time' must be ISO 8601, e.g. 2026-12-05T17:30") from None


def _start() -> tuple[float, float] | None:
    """Optional driver start point: ?from_lat=..&from_lon=.. (both or neither)."""
    if request.args.get("from_lat") is None and request.args.get("from_lon") is None:
        return None
    return _num("from_lat", -90, 90), _num("from_lon", -180, 180)


def _n() -> int:
    try:
        return min(max(int(request.args.get("n", 3)), 1), 10)
    except ValueError:
        raise ApiError("'n' must be an integer") from None


def _jsonable(obj: Any) -> Any:
    """dataclasses -> dicts, datetimes -> ISO strings (recursively)."""
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: _jsonable(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, (list, tuple)):
        return [_jsonable(x) for x in obj]
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    return obj


@lru_cache(maxsize=256)
def _geocode(address: str) -> tuple[float, float]:
    """Typed addresses hit Nominatim at 1 request/second, so remember the answers."""
    return geocache.geocode_address(address)


# --------------------------------------------------------------------------
# Endpoints
# --------------------------------------------------------------------------
# Lots with a sensor board configured at startup. Simulated sensors are also made on demand for any lot that
# appears in a result (see sensors.ensure_node), but those are not boards, so the map doesn't mark them.
BOARD_LOTS = frozenset(n.park_num for n in sensors.nodes().values())


_HERE = os.path.dirname(os.path.abspath(__file__))
# The built React website (client/ -> `npm run build:pi` puts it here). On Vercel the web service serves it instead.
WEB_DIR = os.path.join(_HERE, "web")
STATIC_DIR = os.path.join(_HERE, "static")


@app.get("/")
def index():
    """The full ParkSmart website when it has been built into server/web, else the Pi's simple page."""
    if os.path.isfile(os.path.join(WEB_DIR, "index.html")):
        resp = send_from_directory(WEB_DIR, "index.html")
        resp.headers["Cache-Control"] = "no-cache"
        return resp
    return send_from_directory(STATIC_DIR, "parksmart.html")


@app.get("/prototype")
def prototype():
    """The original one-file Pi page."""
    return send_from_directory(STATIC_DIR, "parksmart.html")


@app.get("/assets/<path:name>")
def web_assets(name: str):
    """The website's scripts, styles and fonts (file names change with every build, so cache them for good)."""
    resp = send_from_directory(os.path.join(WEB_DIR, "assets"), name, max_age=31536000)
    return resp


@app.get("/map/<path:name>")
def offline_map(name: str):
    """The offline street map (server/web/map/toronto.pmtiles). Range requests are supported, which the map reader needs."""
    return send_from_directory(os.path.join(WEB_DIR, "map"), name, conditional=True)


@app.get("/api/health")
def health():
    return jsonify(ok=True, lots=len(geocache.load_geocache()), sensors=sorted(sensors.nodes()))


@app.get("/api/suggestions")
def suggestions():
    if request.args.get("address"):
        try:
            origin = _geocode(request.args["address"].strip())
        except geocache.NoResultError:
            raise ApiError("address not found", 404) from None
        except geocache.GeocodeError as exc:
            # No internet (e.g. on the Pi's own hotspot): try car park addresses and well-known places.
            origin = offline_places.find(request.args["address"])
            if origin is None:
                raise ApiError("Address search needs internet. Try a car park address, a landmark, or tap the map.", 502) from exc
        except ValueError as exc:                         # e.g. Google backend chosen but no API key
            origin = offline_places.find(request.args["address"])
            if origin is None:
                raise ApiError(f"address search isn't set up on this server: {exc}", 503) from None
    else:
        origin = (_num("lat", -90, 90), _num("lon", -180, 180))

    when = _time()
    try:
        recs = sim.fetch(origin, when, n=_n(), start=_start())
    except RuntimeError as exc:                           # e.g. geocache.json missing
        raise ApiError(str(exc), 503) from None
    suggestions_out = _jsonable(recs)
    for s in suggestions_out:
        s["node"] = _node_info(s["park_num"])
    return jsonify(
        origin={"lat": origin[0], "lon": origin[1]},
        arrive_at=(recs[0].when if recs else sim._aware(when) if when else datetime.now(sim.LOCAL_TZ)).isoformat(),
        suggestions=suggestions_out,
    )


def _node_info(park_num: int) -> dict[str, Any]:
    """Which sensor (if any) stands behind a lot's numbers, so the client can say where they come from.

    kind: "hardware" (a real board), "simulated" (fakesensor.py on this server) or "none".
    live: the last reading is fresh. Uses the cache filled by the suggestion that was just computed.
    """
    for lot_id, node in sensors.nodes().items():
        if node.park_num == park_num:
            last = sensors.get_last_known(lot_id)
            return {
                "kind": "simulated" if node.is_fake else "hardware",
                "lot_id": lot_id,
                "host": None if node.is_fake else node.url,
                "live": bool(last and last.is_fresh()),
            }
    return {"kind": "none", "lot_id": None, "host": None, "live": False}


@app.get("/api/sensors")
def sensors_status():
    """Every sensor node and whether it answers right now (asks them all in parallel)."""
    readings = sensors.fetch_all()
    return jsonify(sensors=[
        {"lot_id": lot_id, "park_num": node.park_num, "hardware": not node.is_fake,
         "host": None if node.is_fake else node.url, "reachable": r is not None,
         "occupied": r.occupied if r else None, "capacity": r.capacity if r else None,
         "seq": r.seq if r else None, "uptime_s": r.uptime_s if r else None}
        for lot_id, node in sensors.nodes().items()
        for r in [readings.get(lot_id)]
    ])


@lru_cache(maxsize=1024)
def _autocomplete(query: str, limit: int) -> tuple[dict[str, Any], ...]:
    return tuple(geocache.autocomplete(query, limit))


@app.get("/api/autocomplete")
def autocomplete():
    """Address suggestions for the search box. `q` (3+ characters), optional `limit` (1-8, default 5)."""
    q = " ".join(request.args.get("q", "").split())[:120]
    if len(q) < 3:
        return jsonify(query=q, results=[])
    try:
        limit = min(8, max(1, int(request.args.get("limit", 5))))
    except ValueError:
        raise ApiError("limit must be a whole number") from None
    try:
        results = _autocomplete(q.lower(), limit)
    except geocache.GeocodeError:
        # No internet: suggest from car parks and well-known places stored on this server.
        return jsonify(query=q, results=offline_places.search(q, limit), offline=True)
    return jsonify(query=q, results=list(results))


@app.get("/api/lots")
def lots():
    return jsonify(lots=[
        {"park_num": g.park_num, "address": g.address, "lat": g.lat, "lon": g.lon,
         "total_spaces": g.spaces, "has_sensor": g.park_num in BOARD_LOTS}
        for g in sorted(geocache.load_geocache().values(), key=lambda g: g.park_num)
    ])


@app.get("/api/lots/<int:park_num>")
def lot_detail(park_num: int):
    """One lot: address, capacity, and its kind (surface / underground) with its number of levels."""
    entry = geocache.load_geocache().get(park_num)
    hist = sim.load_history().get(park_num)
    if entry is None and hist is None:
        raise ApiError("unknown lot", 404)
    capacity = (entry.spaces if entry else None) or (hist.capacity if hist else None)
    return jsonify(
        park_num=park_num,
        address=entry.address if entry else None,
        lat=entry.lat if entry else None,
        lon=entry.lon if entry else None,
        total_spaces=capacity,
        has_sensor=park_num in BOARD_LOTS,
        **lot_meta.lot_meta(park_num, capacity),
    )


@app.get("/api/lots/<int:park_num>/forecast")
def lot_forecast(park_num: int):
    """Expected free spaces through one day (?date=YYYY-MM-DD, default today), every `step` minutes.

    Uses the same historical time-of-day model as the suggestions (quarterly peak x daily shape),
    so night is quiet and early afternoon is busiest.
    """
    entry = geocache.load_geocache().get(park_num)
    hist = sim.load_history().get(park_num)
    if entry is None and hist is None:
        raise ApiError("unknown lot", 404)
    capacity = (entry.spaces if entry else None) or (hist.capacity if hist else None)
    if not capacity:
        raise ApiError("no capacity known for this lot", 404)

    raw = request.args.get("date")
    try:
        day = date.fromisoformat(raw) if raw else datetime.now(sim.LOCAL_TZ).date()
    except ValueError:
        raise ApiError("'date' must be YYYY-MM-DD") from None
    try:
        step = min(max(int(request.args.get("step", 60)), 15), 180)
    except ValueError:
        raise ApiError("'step' must be an integer number of minutes") from None

    start = datetime.combine(day, datetime.min.time(), tzinfo=sim.LOCAL_TZ)
    peak = peak_fraction(hist, (day.month - 1) // 3 + 1)
    points = []
    for i in range(0, 24 * 60 + 1, step):
        t = start + timedelta(minutes=i)
        occupied = round(capacity * occupancy_fraction(peak, t))
        points.append({"time": t.isoformat(), "occupied": occupied, "free": max(capacity - occupied, 0)})
    return jsonify(park_num=park_num, date=day.isoformat(), total_spaces=capacity, points=points)


@app.get("/api/lots/<int:park_num>/history")
def lot_history(park_num: int):
    entry = geocache.load_geocache().get(park_num)
    hist = sim.load_history().get(park_num)
    if entry is None and hist is None:
        raise ApiError("unknown lot", 404)
    return jsonify(
        park_num=park_num,
        address=entry.address if entry else None,
        capacity=hist.capacity if hist else None,
        records=[{"year": r.year, "quarter": r.quarter, "total_spaces": r.total_spaces, "peak_pct": r.peak_pct}
                 for r in (hist.records if hist else ())],
    )


@app.get("/api/lots/<int:park_num>/led")
def lot_led(park_num: int):
    """What a board polls to light its own LED: this lot's status colour now (or at ?time=)."""
    ctx = sim.build_lot_context(park_num, _time())
    if ctx is None:
        raise ApiError("unknown lot", 404)
    rec = sim.calculate(ctx)
    return jsonify(park_num=park_num, status=rec.status, est_free_at_arrival=rec.est_free_at_arrival,
                   p_space_available=rec.p_space_available, source=rec.source)


if __name__ == "__main__":
    # 0.0.0.0 so other devices on the Pi's network (boards, your Mac, a phone) can reach it.
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "5000")), debug=os.getenv("FLASK_DEBUG") == "1")