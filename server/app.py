"""app.py: the HTTP server the React frontend and the lot boards talk to.

Run (on the Pi or your laptop):
    pip install -r requirements.txt
    python3 app.py                       # http://0.0.0.0:5000

Endpoints (all JSON):
    GET /api/health
    GET /api/suggestions?lat=43.6685&lon=-79.385&time=2026-12-05T17:30&n=3
        or ?address=20 Charles St E      (one live geocode; coordinates are faster)
        `time` = the client's estimated arrival time; leave it out for "leaving now".
    GET /api/lots                         every lot (for the map markers)
    GET /api/lots/<park_num>/history      7 quarters of peak occupancy (for the trend panel)
    GET /api/lots/<park_num>/led[?time=]  a board's own LED colour: {"status": "GREEN", ...}
"""
from __future__ import annotations

import dataclasses
import os
from datetime import datetime
from functools import lru_cache
from typing import Any

from flask import Flask, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException

import server.geocache as geocache
import server.sensors as sensors
import server.sim as sim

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
@app.get("/")
def index():
    """Serve the web page from the Pi itself, so the page and the API share one origin."""
    return send_from_directory(os.path.join(os.path.dirname(os.path.abspath(__file__)), "static"), "parksmart.html")


@app.get("/api/health")
def health():
    return jsonify(ok=True, lots=len(geocache.load_geocache()), sensors=list(sensors.nodes()))


def _with_nodes(items: list[dict]) -> list[dict]:
    """Say which kind of node each suggestion's live data came from."""
    for it in items:
        node = {"kind": "none", "lot_id": None, "host": None, "live": False}
        for lot_id, n in sensors.nodes().items():
            if n.park_num == it["park_num"]:
                node = {"kind": "simulated" if n.is_fake else "board", "lot_id": lot_id,
                        "host": None if n.is_fake else n.url, "live": it["source"] != "historical"}
                break
        it["node"] = node
    return items


@app.get("/api/sensors")
def sensors_status():
    """Poll every sensor now and say what each one is: real board over HTTP, or simulated on the Pi."""
    readings = sensors.fetch_all()
    out = []
    for lot_id, node in sensors.nodes().items():
        r = readings.get(lot_id)
        out.append({"lot_id": lot_id, "park_num": node.park_num,
                    "hardware": not node.is_fake, "host": None if node.is_fake else node.url,
                    "reachable": r is not None,
                    "occupied": r.occupied if r else None, "capacity": r.capacity if r else None,
                    "seq": r.seq if r else None, "uptime_s": r.uptime_s if r else None})
    return jsonify(sensors=out)


@app.get("/api/suggestions")
def suggestions():
    if request.args.get("address"):
        try:
            origin = _geocode(request.args["address"].strip())
        except geocache.NoResultError:
            raise ApiError("address not found", 404) from None
        except (geocache.GeocodeError, ValueError) as exc:
            raise ApiError(f"geocoding failed: {exc}", 502) from None
    else:
        origin = (_num("lat", -90, 90), _num("lon", -180, 180))

    when = _time()
    try:
        recs = sim.fetch(origin, when, n=_n(), start=_start())
    except RuntimeError as exc:                           # e.g. geocache.json missing
        raise ApiError(str(exc), 503) from None
    return jsonify(
        origin={"lat": origin[0], "lon": origin[1]},
        arrive_at=(recs[0].when if recs else sim._aware(when) if when else datetime.now(sim.LOCAL_TZ)).isoformat(),
        suggestions=_with_nodes(_jsonable(recs)),
    )


@app.get("/api/lots")
def lots():
    return jsonify(lots=[
        {"park_num": g.park_num, "address": g.address, "lat": g.lat, "lon": g.lon,
         "total_spaces": g.spaces, "has_sensor": sensors.has_sensor(g.park_num)}
        for g in sorted(geocache.load_geocache().values(), key=lambda g: g.park_num)
    ])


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