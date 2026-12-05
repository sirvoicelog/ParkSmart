"""Realtime sensor layer: the Pi *asks* each lot's board for its status.

The two hardware nodes (ESP32-S3 and the second Wi-Fi Arduino) each pretend to be
one lot's entry/exit counter and run a tiny HTTP server on the local network:

    GET http://<board-ip>/status   ->   JSON (see EXAMPLE_PAYLOAD)

sim.py never talks HTTP itself; it just calls:

    sensors.fetch_reading("lot_1")            # ask the lot right now
    sensors.fetch_reading_by_park_num(1)      # same, by Car Park Number (None if no sensor there)
    sensors.fetch_all()                       # ask every lot in parallel

Each returns a SensorReading, or None if the board is unreachable or sent junk, so
the caller can fall back to the historical estimate.

What a lot reports (what a real gate/loop-counter system could produce):
    occupied, capacity            how full the lot is, and its max
    entries_total, exits_total    monotonic gate counters (-> arrival/departure RATES)
    last_entry_ago_s              "last park": seconds since a car pulled in
    last_exit_ago_s               seconds since a car left
The boards have no real-time clock, so they send AGES ("14 s ago"), not timestamps.
The Pi stamps the reply on receipt and converts them to absolute time.
"""
from __future__ import annotations

import os
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

import requests

STALE_AFTER_S = 120.0     # a cached reading older than this is not "fresh"
HISTORY_LEN = 120         # readings kept per lot, used for flow rates
DEFAULT_TIMEOUT_S = 1.5   # LAN request; keep short so a dead board can't stall a recommendation


@dataclass(frozen=True)
class SensorNode:
    park_num: int          # Car Park Number in validated_data.csv (joins to history + geocache)
    host: str              # board IP or mDNS name
    port: int = 80
    path: str = "/status"

    @property
    def url(self) -> str:
        return f"http://{self.host}:{self.port}{self.path}"

    @property
    def is_fake(self) -> bool:
        """No HTTP: answer from fakesensor.py. True for host "fake" or "local"."""
        return self.host in FAKE_HOSTS


FAKE_HOSTS = ("fake", "local")

# lot_id -> node. PLACEHOLDERS: set the real hosts (or export PARKSMART_LOT1_HOST etc.)
# and choose which two real lots the boards stand in for.
# Tip: export PARKSMART_LOT1_HOST=fake to make a real board's lot answer from fakesensor.py.
REAL_SENSOR_NODES: dict[str, SensorNode] = {
    "lot_1": SensorNode(park_num=1, host=os.getenv("PARKSMART_LOT1_HOST", "10.42.0.121")),  # ESP32-S3
    "lot_2": SensorNode(park_num=3, host=os.getenv("PARKSMART_LOT2_HOST", "192.168.1.52")),  # Arduino
}

# Simulated sensors are made ON DEMAND: any lot that shows up in a result and has no hardware board gets a
# fake one (answering from fakesensor.py, no HTTP) the first time it is needed. See ensure_node().
# Set PARKSMART_FAKE_SENSORS=0 to switch that off (lots without a board then use history only).
# PARKSMART_FAKE_PARKS="5,304" optionally pre-creates some at startup.
USE_LOCAL_FAKES = os.getenv("PARKSMART_FAKE_SENSORS", "1") != "0"
FAKE_PARK_NUMS = tuple(int(x) for x in os.getenv("PARKSMART_FAKE_PARKS", "").split(",") if x.strip())  # optional pre-made fakes
LOCALLY_FAKE_SENSORS: dict[str, SensorNode] = {
    f"fake_{n}": SensorNode(park_num=n, host="fake") for n in FAKE_PARK_NUMS
} if USE_LOCAL_FAKES else {}

SENSOR_NODES: dict[str, SensorNode] = {**REAL_SENSOR_NODES, **LOCALLY_FAKE_SENSORS}
_nodes_lock = threading.Lock()   # SENSOR_NODES grows at runtime (on-demand fakes) while request threads read it


def nodes() -> dict[str, SensorNode]:
    """A snapshot of every registered node (hardware + fakes made so far). Safe to iterate."""
    with _nodes_lock:
        return dict(SENSOR_NODES)


def ensure_node(park_num: int) -> tuple[str, SensorNode] | None:
    """The node for this lot. If it has no hardware board and on-demand fakes are on, make a simulated one."""
    with _nodes_lock:
        for lot_id, node in SENSOR_NODES.items():
            if node.park_num == park_num:
                return lot_id, node
        if not USE_LOCAL_FAKES:
            return None
        lot_id = f"fake_{park_num}"
        node = SENSOR_NODES[lot_id] = SensorNode(park_num=park_num, host="fake")
        return lot_id, node


@dataclass(frozen=True)
class SensorReading:
    lot_id: str
    park_num: int | None
    received_at: float           # Pi clock, epoch seconds
    seq: int                     # board packet counter; gaps = missed polls (fine) or reboot
    occupied: int                # cars inside right now
    capacity: int                # max occupancy
    entries_total: int           # gate counter since boot
    exits_total: int
    last_entry_ts: float | None  # absolute time of last car in ("last park")
    last_exit_ts: float | None   # absolute time of last car out
    uptime_s: int                # drops => board rebooted, counters reset
    status: str                  # "ok" | "degraded" | "offline"

    @property
    def free(self) -> int:
        return max(self.capacity - self.occupied, 0)

    @property
    def occupancy_pct(self) -> float:
        return 100.0 * self.occupied / self.capacity if self.capacity else 0.0

    def age_s(self, now: float | None = None) -> float:
        return (now if now is not None else time.time()) - self.received_at

    def is_fresh(self, now: float | None = None) -> bool:
        return self.status != "offline" and self.age_s(now) <= STALE_AFTER_S


class SensorPayloadError(ValueError):
    pass


def _req_int(payload: dict[str, Any], key: str) -> int:
    try:
        return int(payload[key])
    except (KeyError, TypeError, ValueError) as exc:
        raise SensorPayloadError(f"missing or non-integer '{key}'") from exc


def parse_payload(lot_id: str, payload: dict[str, Any], *, now: float | None = None) -> SensorReading:
    """Validate a board's JSON and turn it into a SensorReading."""
    now = now if now is not None else time.time()
    if not isinstance(payload, dict):
        raise SensorPayloadError("payload is not a JSON object")

    capacity = _req_int(payload, "capacity")
    if capacity <= 0:
        raise SensorPayloadError("'capacity' must be > 0")
    occupied = min(max(_req_int(payload, "occupied"), 0), capacity)  # clamp sensor glitches

    def _ts(key: str) -> float | None:
        ago = payload.get(key)
        if ago is None:
            return None
        try:
            return now - max(float(ago), 0.0)
        except (TypeError, ValueError) as exc:
            raise SensorPayloadError(f"non-numeric '{key}'") from exc

    status = str(payload.get("status", "ok"))
    if status not in {"ok", "degraded", "offline"}:
        status = "degraded"

    node = SENSOR_NODES.get(lot_id)
    return SensorReading(
        lot_id=lot_id,
        park_num=node.park_num if node else None,
        received_at=now,
        seq=int(payload.get("seq", 0)),
        occupied=occupied,
        capacity=capacity,
        entries_total=_req_int(payload, "entries_total"),
        exits_total=_req_int(payload, "exits_total"),
        last_entry_ts=_ts("last_entry_ago_s"),
        last_exit_ts=_ts("last_exit_ago_s"),
        uptime_s=int(payload.get("uptime_s", 0)),
        status=status,
    )


# --------------------------------------------------------------------------
# Cache of what the lots last told us (filled by fetch_*)
# --------------------------------------------------------------------------
_lock = threading.Lock()
_latest: dict[str, SensorReading] = {}
_history: dict[str, deque[SensorReading]] = {}


def _store(reading: SensorReading) -> None:
    with _lock:
        _latest[reading.lot_id] = reading
        _history.setdefault(reading.lot_id, deque(maxlen=HISTORY_LEN)).append(reading)


# --------------------------------------------------------------------------
# Public API: ask the lot
# --------------------------------------------------------------------------
def fetch_reading(lot_id: str, *, timeout_s: float = DEFAULT_TIMEOUT_S) -> SensorReading | None:
    """Ask the lot's board for its current status over HTTP.

    Returns None if the lot is unknown, the board is unreachable/slow, or it sent an
    invalid reply. Never raises for those cases, so callers can just fall back.
    """
    node = SENSOR_NODES.get(lot_id)
    if node is None:
        return None
    try:
        if node.is_fake:
            import server.fakesensor as fakesensor                      # lazy: fakesensor imports sensors
            reading = parse_payload(lot_id, fakesensor.fake_status(node.park_num))
        else:
            resp = requests.get(node.url, timeout=timeout_s)
            resp.raise_for_status()
            reading = parse_payload(lot_id, resp.json())
    except (requests.RequestException, ValueError):  # SensorPayloadError and bad JSON are ValueErrors
        return None
    _store(reading)
    return reading


def fetch_reading_by_park_num(park_num: int, *, timeout_s: float = DEFAULT_TIMEOUT_S) -> SensorReading | None:
    """Ask the sensor at this Car Park Number. None if that lot has no sensor or is unreachable."""
    found = ensure_node(park_num)
    return fetch_reading(found[0], timeout_s=timeout_s) if found else None


def fetch_all(*, timeout_s: float = DEFAULT_TIMEOUT_S) -> dict[str, SensorReading | None]:
    """Ask every lot in parallel. A dead board shows up as None, it doesn't block the rest."""
    lot_ids = list(nodes())
    with ThreadPoolExecutor(max_workers=max(len(lot_ids), 1)) as pool:
        results = list(pool.map(lambda lid: fetch_reading(lid, timeout_s=timeout_s), lot_ids))
    return dict(zip(lot_ids, results))


def has_sensor(park_num: int) -> bool:
    return any(n.park_num == park_num for n in nodes().values())


def get_last_known(lot_id: str) -> SensorReading | None:
    """Most recent successful reading, from cache, no network. Check .is_fresh() before trusting it."""
    with _lock:
        return _latest.get(lot_id)


def get_flow_per_min(lot_id: str, window_s: float = 300.0, *, now: float | None = None) -> tuple[float, float] | None:
    """Observed (arrivals/min, departures/min) from the cached readings in the window.

    These are the At and Dt terms of O(t+1) = O(t) + A(t) - D(t), measured instead of
    modelled. Needs at least two fetches in the window; None if too little data or the
    board rebooted in between.
    """
    now = now if now is not None else time.time()
    with _lock:
        recent = [r for r in _history.get(lot_id, ()) if now - r.received_at <= window_s]
    if len(recent) < 2:
        return None
    first, last = recent[0], recent[-1]
    dt_min = (last.received_at - first.received_at) / 60.0
    if dt_min <= 0 or last.uptime_s < first.uptime_s:
        return None
    return (
        (last.entries_total - first.entries_total) / dt_min,
        (last.exits_total - first.exits_total) / dt_min,
    )


def clear() -> None:
    """Test helper."""
    with _lock:
        _latest.clear()
        _history.clear()


# Exactly what each board's GET /status must return (ArduinoJson on the board):
EXAMPLE_PAYLOAD: dict[str, Any] = {
    "seq": 1042,
    "occupied": 412,
    "capacity": 646,
    "entries_total": 3120,
    "exits_total": 2708,
    "last_entry_ago_s": 14,
    "last_exit_ago_s": 95,
    "uptime_s": 8123,
    "status": "ok",
}