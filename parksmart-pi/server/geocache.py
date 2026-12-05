"""One-time geocache for ParkSmart.

Builds geocache.json from the addresses in validated_data.csv (one entry per
Car Park Number). After that, the app never needs the Maps API to look up its
own lots -- it just calls load_geocache() / nearest_lots().

Usage:
    python3 -m server.geocache --dry-run         # print the queries, no API key needed
    python3 -m server.geocache                   # geocode anything not cached yet
    python3 -m server.geocache --refresh         # re-geocode everything
    python3 -m server.geocache --backend nominatim  # free OpenStreetMap geocoder, no key

Backends:
    geocoding  Google Geocoding API (default). Needs "Geocoding API" enabled on your key's project.
    places     Google Places Text Search (New). Pricier SKU with much lower default quotas.
    nominatim  OpenStreetMap, no key. Limited to 1 request/sec by its usage policy (handled here).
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

from server.data_structs import (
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
    216: "205 McCaul St",       # source has "Mc Caul"
    304: "9 Wellesley St W",
    508: "128 Eighth St",      # source has "Eight St"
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
# Geocoding backends
# --------------------------------------------------------------------------
GEOCODING_URL = "https://maps.googleapis.com/maps/api/geocode/json"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"

BACKENDS = ("geocoding", "places", "nominatim")
DEFAULT_BACKEND = "geocoding"
DEFAULT_DELAY_S = {"geocoding": 0.1, "places": 1.0, "nominatim": 1.1}  # pause between lots
MAX_CONSECUTIVE_API_ERRORS = 3   # stop the run instead of burning through every lot
MAX_RETRIES = 3                  # per request, on 429/5xx, with exponential backoff (2s, 4s, 8s)


class GeocodeError(RuntimeError):
    """Any geocoding failure."""


class NoResultError(GeocodeError):
    """The API worked but found nothing for this address (a data problem, not an API problem)."""


class RateLimitError(GeocodeError):
    """HTTP 429 / OVER_QUERY_LIMIT that survived all retries."""


def _in_toronto(lat: float, lon: float) -> bool:
    return TORONTO_LAT[0] <= lat <= TORONTO_LAT[1] and TORONTO_LON[0] <= lon <= TORONTO_LON[1]


def _error_detail(resp: requests.Response) -> str:
    """Pull Google's real error message out of a failed response (it says WHY)."""
    try:
        body = resp.json()
        err = body.get("error") if isinstance(body, dict) else None
        if isinstance(err, dict):
            return f"{err.get('status', '')}: {err.get('message', '')}".strip(": ")
        if isinstance(body, dict) and body.get("error_message"):
            return str(body["error_message"])
    except ValueError:
        pass
    return resp.text[:300]


def _request(method: str, url: str, *, timeout_s: float, **kwargs: Any) -> requests.Response:
    """HTTP call with retry/backoff on 429 and 5xx, honouring Retry-After."""
    last = ""
    for attempt in range(MAX_RETRIES + 1):
        try:
            resp = requests.request(method, url, timeout=timeout_s, **kwargs)
        except requests.RequestException as exc:
            raise GeocodeError(f"network error: {exc}") from exc
        if resp.status_code == 429 or resp.status_code >= 500:
            last = f"HTTP {resp.status_code}: {_error_detail(resp)}"
            if attempt < MAX_RETRIES:
                retry_after = resp.headers.get("Retry-After", "")
                wait = float(retry_after) if retry_after.replace(".", "", 1).isdigit() else 2.0 * 2 ** attempt
                print(f"    {last} -- retrying in {wait:.0f}s ({attempt + 1}/{MAX_RETRIES})")
                time.sleep(wait)
                continue
            if resp.status_code == 429:
                raise RateLimitError(last)
            raise GeocodeError(last)
        if resp.status_code >= 400:
            raise GeocodeError(f"HTTP {resp.status_code}: {_error_detail(resp)}")
        return resp
    raise GeocodeError(last or "request failed")  # unreachable, keeps type-checkers happy


def _geocode_places(query: str, *, api_key: str, timeout_s: float) -> dict[str, Any]:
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
    resp = _request("POST", TEXT_SEARCH_URL, timeout_s=timeout_s, json=payload, headers=headers)
    places = resp.json().get("places") or []
    if not places:
        raise NoResultError("no results")
    loc = places[0].get("location") or {}
    if "latitude" not in loc or "longitude" not in loc:
        raise NoResultError("result had no location")
    return {"lat": float(loc["latitude"]), "lon": float(loc["longitude"]),
            "formatted_address": places[0].get("formattedAddress", "")}


def _geocode_google(query: str, *, api_key: str, timeout_s: float) -> dict[str, Any]:
    params = {
        "address": query,
        "key": api_key,
        "region": "ca",
        "bounds": f"{TORONTO_LAT[0]},{TORONTO_LON[0]}|{TORONTO_LAT[1]},{TORONTO_LON[1]}",
    }
    resp = _request("GET", GEOCODING_URL, timeout_s=timeout_s, params=params)
    body = resp.json()
    status = body.get("status", "")
    if status == "ZERO_RESULTS":
        raise NoResultError("no results")
    if status == "OVER_QUERY_LIMIT":
        raise RateLimitError(f"OVER_QUERY_LIMIT: {body.get('error_message', '')}".strip(": "))
    if status != "OK":  # REQUEST_DENIED (API not enabled / key restricted), INVALID_REQUEST, ...
        raise GeocodeError(f"{status}: {body.get('error_message', '')}".strip(": "))
    top = body["results"][0]
    loc = top["geometry"]["location"]
    return {"lat": float(loc["lat"]), "lon": float(loc["lng"]),
            "formatted_address": top.get("formatted_address", "")}


def _geocode_nominatim(query: str, *, timeout_s: float) -> dict[str, Any]:
    contact = os.getenv("PARKSMART_CONTACT", "").strip()
    headers = {"User-Agent": f"ParkSmart-student-project/0.1 ({contact or 'no-contact-set'})"}
    params = {
        "q": query,
        "format": "jsonv2",
        "limit": 1,
        "countrycodes": "ca",
        "viewbox": f"{TORONTO_LON[0]},{TORONTO_LAT[1]},{TORONTO_LON[1]},{TORONTO_LAT[0]}",
        "bounded": 1,
    }
    resp = _request("GET", NOMINATIM_URL, timeout_s=timeout_s, params=params, headers=headers)
    hits = resp.json()
    if not hits:
        raise NoResultError("no results")
    return {"lat": float(hits[0]["lat"]), "lon": float(hits[0]["lon"]),
            "formatted_address": hits[0].get("display_name", "")}


# --------------------------------------------------------------------------
# Address autocomplete (the search box's drop-down)
# --------------------------------------------------------------------------
# Nominatim's usage policy forbids search-as-you-type, so suggestions come from Photon, a free
# OpenStreetMap geocoder built for it (https://photon.komoot.io, fair use, no key).
PHOTON_URL = os.getenv("PARKSMART_PHOTON_URL", "https://photon.komoot.io/api/")
TORONTO_CENTRE = (43.6532, -79.3832)


def _photon_label(props: dict[str, Any]) -> tuple[str, str]:
    """(main line, detail line) for one Photon feature, e.g. ("20 Charles St E", "Church-Wellesley, Toronto, M4Y")."""
    street = " ".join(x for x in (props.get("housenumber"), props.get("street")) if x)
    name = props.get("name") or ""
    main = name or street or props.get("city") or ""
    parts = [street] if name and street and name != street else []
    parts += [props.get("district") or props.get("locality"), props.get("city"), props.get("postcode")]
    detail: list[str] = []
    for part in parts:
        if part and part != main and part not in detail:
            detail.append(part)
    return main, ", ".join(detail)


def parse_photon(body: dict[str, Any], limit: int) -> list[dict[str, Any]]:
    """Photon GeoJSON -> [{label, detail, lat, lon}], Toronto only, duplicates dropped."""
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for feat in body.get("features", []):
        try:
            lon, lat = (float(c) for c in feat["geometry"]["coordinates"][:2])
        except (KeyError, TypeError, ValueError):
            continue
        if not _in_toronto(lat, lon):
            continue
        label, detail = _photon_label(feat.get("properties") or {})
        if not label or (label, detail) in seen:
            continue
        seen.add((label, detail))
        out.append({"label": label, "detail": detail, "lat": lat, "lon": lon})
        if len(out) >= limit:
            break
    return out


def autocomplete(query: str, limit: int = 5, *, timeout_s: float = 4.0) -> list[dict[str, Any]]:
    """Up to `limit` Toronto places matching a partly typed address, nearest downtown first.

    No retries: the user is typing, and a slow answer is worse than none. Raises GeocodeError.
    """
    params = {
        "q": query,
        "limit": limit + 5,            # extra, since out-of-town and duplicate hits are dropped
        "lat": TORONTO_CENTRE[0],
        "lon": TORONTO_CENTRE[1],
        "bbox": f"{TORONTO_LON[0]},{TORONTO_LAT[0]},{TORONTO_LON[1]},{TORONTO_LAT[1]}",
        "lang": "en",
    }
    try:
        resp = requests.get(PHOTON_URL, params=params, timeout=timeout_s,
                            headers={"User-Agent": "ParkSmart-student-project/0.1"})
    except requests.RequestException as exc:
        raise GeocodeError(f"network error: {exc}") from exc
    if resp.status_code >= 400:
        raise GeocodeError(f"HTTP {resp.status_code}: {_error_detail(resp)}")
    return parse_photon(resp.json(), limit)


def geocode_query(query: str, *, api_key: str | None = None, backend: str = DEFAULT_BACKEND,
                  timeout_s: float = 10.0) -> dict[str, Any]:
    """Geocode one free-text address. Returns {lat, lon, formatted_address}."""
    if backend not in BACKENDS:
        raise ValueError(f"unknown backend {backend!r}; choose from {BACKENDS}")
    if backend == "nominatim":
        return _geocode_nominatim(query, timeout_s=timeout_s)
    key = (api_key or os.getenv("GOOGLE_MAPS_API_KEY") or "").strip()
    if not key:
        raise ValueError("Missing Google Maps API key. Set GOOGLE_MAPS_API_KEY or use --backend nominatim.")
    fn = _geocode_places if backend == "places" else _geocode_google
    return fn(query, api_key=key, timeout_s=timeout_s)


def _live_backend(backend: str | None) -> str:
    """Backend for live (per-request) lookups: argument > PARKSMART_BACKEND env var > default."""
    return backend or os.getenv("PARKSMART_BACKEND", "").strip() or DEFAULT_BACKEND


def geocode_address(address: AddressStruct | str, *, api_key: str | None = None,
                    backend: str | None = None) -> tuple[float, float]:
    """Geocode a *user-entered* address (the one live lookup the app still needs).

    Accepts an AddressStruct or plain text like "20 Charles St E".
    """
    if isinstance(address, str):
        text = address.strip()
    else:
        text = _address_string(
            address.street_num if isinstance(address.street_num, int) else None,
            address.street_name if isinstance(address.street_name, str) else "",
            address.street_type if isinstance(address.street_type, int) else None,
            address.street_dir if isinstance(address.street_dir, int) else None,
        )
    if not text:
        raise ValueError("empty address")
    result = geocode_query(build_query(text), api_key=api_key, backend=_live_backend(backend))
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


def _read_cache(path: Path | None = None) -> dict[str, dict[str, Any]]:
    path = path or CACHE_PATH
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _write_cache(cache: dict[str, dict[str, Any]], path: Path | None = None) -> None:
    path = path or CACHE_PATH
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)  # atomic, so an interrupted run never corrupts the cache


def build_geocache(*, refresh: bool = False, dry_run: bool = False, backend: str = DEFAULT_BACKEND,
                   delay_s: float | None = None) -> dict[str, dict[str, Any]]:
    lots = load_lots_from_csv()
    cache = _read_cache()
    delay = DEFAULT_DELAY_S[backend] if delay_s is None else delay_s

    if not dry_run and backend != "nominatim" and not (os.getenv("GOOGLE_MAPS_API_KEY") or "").strip():
        raise ValueError("Set GOOGLE_MAPS_API_KEY (or use --backend nominatim / --dry-run).")

    todo = [p for p in sorted(lots) if refresh or cache.get(str(p), {}).get("status") != "ok"]
    print(f"{len(lots)} lots in CSV, {len(lots) - len(todo)} already cached, {len(todo)} to fetch "
          f"(backend={backend}, {delay:g}s between lots)")

    api_errors = 0  # consecutive API-level failures (quota, auth, network); "no result" doesn't count
    for i, park in enumerate(todo, 1):
        info = lots[park]
        query = build_query(info["address"])
        if dry_run:
            print(f"CP{park}: {query}")
            continue
        entry: dict[str, Any] = {
            "park_num": park, "address": info["address"], "query": query,
            "spaces": info["spaces"], "backend": backend,
        }
        try:
            hit = geocode_query(query, backend=backend)
            entry.update(hit)
            entry["status"] = "ok" if _in_toronto(hit["lat"], hit["lon"]) else "out_of_bounds"
            api_errors = 0
        except NoResultError as exc:
            entry.update(lat=None, lon=None, status="failed", error=str(exc))
            api_errors = 0
        except GeocodeError as exc:
            entry.update(lat=None, lon=None, status="failed", error=str(exc))
            api_errors += 1

        # never replace a good cached result with a failure
        if not (entry["status"] != "ok" and cache.get(str(park), {}).get("status") == "ok"):
            cache[str(park)] = entry
            _write_cache(cache)  # save after every lot so the run is resumable
        print(f"[{i}/{len(todo)}] CP{park}: {entry['status']}  {info['address']}"
              + (f"  <- {entry['error']}" if entry.get("error") else ""))

        if api_errors >= MAX_CONSECUTIVE_API_ERRORS:
            print(f"\nStopping: {api_errors} API errors in a row, so this is a quota/key/network problem, "
                  f"not bad addresses.\nLast error: {entry['error']}\n"
                  "Fix it (see the message above), then re-run; finished lots are kept and only the rest are retried.\n"
                  "No Google quota? Try:  python3 -m server.geocache --backend nominatim")
            return cache
        time.sleep(delay)

    if not dry_run:
        bad = [p for p, e in cache.items() if e.get("status") != "ok"]
        if bad:
            print(f"\n{len(bad)} lots need attention (check ADDRESS_OVERRIDES and re-run): "
                  + ", ".join(f"CP{p}" for p in sorted(bad, key=int)))
        else:
            print("\nAll lots geocoded.")
    return cache


def load_geocache(path: Path | None = None) -> dict[int, GeoEntry]:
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



def closest_lots(origin: AddressStruct | str, n: int = 3, *, backend: str | None = None,
                 api_key: str | None = None, max_m: float | None = None) -> list[tuple[GeoEntry, float]]:
    """Address in, closest n lots out: [(GeoEntry, distance_m), ...], nearest first.

    One live geocode of the origin, then a local search of the cache (no further API calls).
    """
    lat, lon = geocode_address(origin, api_key=api_key, backend=backend)
    return nearest_lots(lat, lon, n, max_m=max_m)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--refresh", action="store_true", help="re-geocode lots that are already cached")
    ap.add_argument("--dry-run", action="store_true", help="print queries without calling the API")
    ap.add_argument("--backend", choices=BACKENDS, default=None,
                    help=f"geocoder (default: $PARKSMART_BACKEND or {DEFAULT_BACKEND})")
    ap.add_argument("--near", metavar="ADDRESS", help='list the closest lots to an address, e.g. --near "20 Charles St E"')
    ap.add_argument("-n", type=int, default=3, help="how many lots for --near (default 3)")
    ap.add_argument("--delay", type=float, default=None, help="seconds between lots (default depends on backend)")
    args = ap.parse_args()
    if args.near:
        for g, d in closest_lots(args.near, args.n, backend=args.backend):
            print(f"CP{g.park_num:<4} {d:7.0f} m   {g.spaces or '?':>5} spaces   {g.address}")
    else:
        build_geocache(refresh=args.refresh, dry_run=args.dry_run,
                       backend=_live_backend(args.backend), delay_s=args.delay)