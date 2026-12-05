"""One-time geocache for ParkSmart.

Builds geocache.json from the addresses in validated_data.csv (one entry per
Car Park Number). After that, the app never needs the Maps API to look up its
own lots -- it just calls load_geocache() / nearest_lots().

Usage:
    python geocache.py --dry-run     # print the queries, no API key needed
    python geocache.py               # geocode anything not cached yet
    python geocache.py --refresh     # re-geocode everything
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any

import requests

from data_structs import (
    AddressStruct,
    CODE_TO_DIRECTION,
    CODE_TO_SUFFIX,
    DEFAULT_COLUMNS,
)

BASE_DIR = Path(__file__).resolve().parent
VALIDATED_CSV = BASE_DIR / "validated_data.csv"
CACHE_PATH = BASE_DIR / "geocache.json"

TEXT_SEARCH_URL = "https://places.googleapis.com/v1/places:searchText"

# Rough Toronto bounding box: used to bias the search and to reject bad hits.
TORONTO_LAT = (43.58, 43.86)
TORONTO_LON = (-79.64, -79.11)

# validated_data.csv lost some address tokens when it was cleaned (an unknown
# street suffix is dropped, e.g. "Via Italia" -> "Via"), and one lot name has a
# typo in later quarters. Fix those by hand; the originals are in
# "Parking Occupancy.csv".
ADDRESS_OVERRIDES: dict[int, str] = {
    42: "91 Via Italia",
    107: "251 MacPherson Ave",
    187: "116 Winners Circle",
    304: "9 Wellesley St W",
    602: "1503 Bayview Ave",
}


# --------------------------------------------------------------------------
# Reading the lots out of validated_data.csv
# --------------------------------------------------------------------------
def _int_or_none(text: str) -> int | None:
    text = text.strip()
    return int(text) if text.lstrip("-").isdigit() else None


def _address_string(num: int | None, name: str, type_code: int | None, dir_code: int | None) -> str:
    parts: list[str] = []
    if num is not None:
        parts.append(str(num))
    if name.strip():
        parts.append(name.strip())
    if type_code is not None and type_code in CODE_TO_SUFFIX:
        parts.append(CODE_TO_SUFFIX[type_code])
    if dir_code is not None and dir_code in CODE_TO_DIRECTION:
        parts.append(CODE_TO_DIRECTION[dir_code])
    return " ".join(parts)


def load_lots_from_csv(path: Path = VALIDATED_CSV) -> dict[int, dict[str, Any]]:
    """Return {park_num: {"address": str, "spaces": int}}.

    The address comes from the earliest row for each lot (the cleanest one);
    capacity comes from the latest row, since it occasionally changes.
    """
    rows: list[dict[str, str]] = []
    with path.open(encoding="utf-8", newline="") as f:
        for raw in csv.reader(f):
            if raw:
                rows.append(dict(zip(DEFAULT_COLUMNS, raw)))

    rows.sort(key=lambda r: (_int_or_none(r["Year"]) or 0, _int_or_none(r["Quarter"]) or 0))

    lots: dict[int, dict[str, Any]] = {}
    for r in rows:
        park = _int_or_none(r["Car Park Number"])
        if park is None:
            continue
        entry = lots.setdefault(
            park,
            {
                "address": _address_string(
                    _int_or_none(r["Street Number"]),
                    r["Street Name"],
                    _int_or_none(r["Street Type"]),
                    _int_or_none(r["Street Direction"]),
                ),
                "spaces": None,
            },
        )
        spaces = _int_or_none(r["Total Available Spaces"])
        if spaces is not None:
            entry["spaces"] = spaces  # rows are oldest -> newest, so this ends as latest

    for park, addr in ADDRESS_OVERRIDES.items():
        if park in lots:
            lots[park]["address"] = addr
    return lots


def build_query(address: str) -> str:
    return f"{address}, Toronto, ON, Canada"


# --------------------------------------------------------------------------
# Geocoding (Google Places "searchText", same API mapsAPIfetcher already uses)
# --------------------------------------------------------------------------
class GeocodeError(RuntimeError):
    pass


def _in_toronto(lat: float, lon: float) -> bool:
    return TORONTO_LAT[0] <= lat <= TORONTO_LAT[1] and TORONTO_LON[0] <= lon <= TORONTO_LON[1]


def geocode_query(query: str, *, api_key: str, timeout_s: float = 10.0) -> dict[str, Any]:
    """Geocode one free-text address. Returns {lat, lon, formatted_address}."""
    payload = {
        "textQuery": query,
        "maxResultCount": 1,
        "locationBias": {
            "rectangle": {
                "low": {"latitude": TORONTO_LAT[0], "longitude": TORONTO_LON[0]},
                "high": {"latitude": TORONTO_LAT[1], "longitude": TORONTO_LON[1]},
            }
        },
    }
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": "places.location,places.formattedAddress",
    }
    try:
        resp = requests.post(TEXT_SEARCH_URL, json=payload, headers=headers, timeout=timeout_s)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise GeocodeError(str(exc)) from exc

    places = resp.json().get("places") or []
    if not places:
        raise GeocodeError("no results")
    loc = places[0].get("location") or {}
    if "latitude" not in loc or "longitude" not in loc:
        raise GeocodeError("result had no location")
    return {
        "lat": float(loc["latitude"]),
        "lon": float(loc["longitude"]),
        "formatted_address": places[0].get("formattedAddress", ""),
    }


def geocode_address(address: AddressStruct, *, api_key: str | None = None) -> tuple[float, float]:
    """Geocode a *user-entered* address (the one live lookup the app still needs)."""
    key = (api_key or os.getenv("GOOGLE_MAPS_API_KEY") or "").strip()
    if not key:
        raise ValueError("Missing Google Maps API key. Set GOOGLE_MAPS_API_KEY or pass api_key.")
    text = _address_string(
        address.street_num if isinstance(address.street_num, int) else None,
        address.street_name if isinstance(address.street_name, str) else "",
        address.street_type if isinstance(address.street_type, int) else None,
        address.street_dir if isinstance(address.street_dir, int) else None,
    )
    result = geocode_query(build_query(text), api_key=key)
    return result["lat"], result["lon"]


# --------------------------------------------------------------------------
# Cache file
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class GeoEntry:
    park_num: int
    address: str
    lat: float
    lon: float
    spaces: int | None
    status: str  # "ok" | "out_of_bounds" | "failed"


def _read_cache(path: Path = CACHE_PATH) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _write_cache(cache: dict[str, dict[str, Any]], path: Path = CACHE_PATH) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)  # atomic, so an interrupted run never corrupts the cache


def build_geocache(*, refresh: bool = False, dry_run: bool = False, delay_s: float = 0.1) -> dict[str, dict[str, Any]]:
    lots = load_lots_from_csv()
    cache = _read_cache()

    key = (os.getenv("GOOGLE_MAPS_API_KEY") or "").strip()
    if not dry_run and not key:
        raise ValueError("Set GOOGLE_MAPS_API_KEY (or use --dry-run).")

    todo = [p for p in sorted(lots) if refresh or cache.get(str(p), {}).get("status") != "ok"]
    print(f"{len(lots)} lots in CSV, {len(lots) - len(todo)} already cached, {len(todo)} to fetch")

    for i, park in enumerate(todo, 1):
        info = lots[park]
        query = build_query(info["address"])
        if dry_run:
            print(f"CP{park}: {query}")
            continue
        entry: dict[str, Any] = {
            "park_num": park,
            "address": info["address"],
            "query": query,
            "spaces": info["spaces"],
        }
        try:
            hit = geocode_query(query, api_key=key)
            entry.update(hit)
            entry["status"] = "ok" if _in_toronto(hit["lat"], hit["lon"]) else "out_of_bounds"
        except GeocodeError as exc:
            entry.update(lat=None, lon=None, status="failed", error=str(exc))
        cache[str(park)] = entry
        _write_cache(cache)  # save after every lot so the run is resumable
        print(f"[{i}/{len(todo)}] CP{park}: {entry['status']}  {info['address']}")
        time.sleep(delay_s)

    if not dry_run:
        bad = [p for p, e in cache.items() if e.get("status") != "ok"]
        if bad:
            print(f"\n{len(bad)} lots need attention (add to ADDRESS_OVERRIDES and re-run): "
                  + ", ".join(f"CP{p}" for p in sorted(bad, key=int)))
    return cache


def load_geocache(path: Path = CACHE_PATH) -> dict[int, GeoEntry]:
    """Load usable (status == ok) lots keyed by Car Park Number."""
    out: dict[int, GeoEntry] = {}
    for key, e in _read_cache(path).items():
        if e.get("status") == "ok":
            out[int(key)] = GeoEntry(
                park_num=int(key),
                address=e["address"],
                lat=e["lat"],
                lon=e["lon"],
                spaces=e.get("spaces"),
                status="ok",
            )
    return out


# --------------------------------------------------------------------------
# Distance helpers (replace get_near_lots)
# --------------------------------------------------------------------------
def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6_371_000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def nearest_lots(lat: float, lon: float, n: int = 5, *, cache: dict[int, GeoEntry] | None = None,
                 max_m: float | None = None) -> list[tuple[GeoEntry, float]]:
    """The n closest cached lots to (lat, lon) as [(GeoEntry, distance_m)]."""
    lots = cache if cache is not None else load_geocache()
    ranked = sorted(((g, haversine_m(lat, lon, g.lat, g.lon)) for g in lots.values()), key=lambda t: t[1])
    if max_m is not None:
        ranked = [t for t in ranked if t[1] <= max_m]
    return ranked[:n]


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--refresh", action="store_true", help="re-geocode lots that are already cached")
    ap.add_argument("--dry-run", action="store_true", help="print queries without calling the API")
    args = ap.parse_args()
    build_geocache(refresh=args.refresh, dry_run=args.dry_run)