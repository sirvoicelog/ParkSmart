"""Search that works with no internet (the Pi's own Wi-Fi hotspot has none).

When the online geocoders can't be reached, the search box still finds:
  * Green P car parks, by their address (from geocache.json), and
  * well-known Toronto places, from the list below.
Matching is simple: every word typed must start a word in the name.
"""
from __future__ import annotations

import re
from typing import Any

import server.geocache as geocache

# (name, area, lat, lon). Approximate centre points; the search ranks lots around them, so a few metres is fine.
LANDMARKS: tuple[tuple[str, str, float, float], ...] = (
    ("Union Station", "Front St W", 43.6453, -79.3806),
    ("CN Tower", "Bremner Blvd", 43.6426, -79.3871),
    ("Rogers Centre", "Blue Jays Way", 43.6414, -79.3894),
    ("Scotiabank Arena", "Bay St", 43.6435, -79.3791),
    ("Ripley's Aquarium", "Bremner Blvd", 43.6424, -79.3860),
    ("Roy Thomson Hall", "King St W", 43.6466, -79.3863),
    ("Eaton Centre", "Yonge St", 43.6544, -79.3807),
    ("Yonge-Dundas Square", "Yonge St", 43.6561, -79.3802),
    ("Massey Hall", "Shuter St", 43.6542, -79.3790),
    ("City Hall", "Nathan Phillips Square", 43.6534, -79.3841),
    ("St. Lawrence Market", "Front St E", 43.6487, -79.3716),
    ("Distillery District", "Mill St", 43.6503, -79.3596),
    ("Harbourfront Centre", "Queens Quay W", 43.6387, -79.3817),
    ("Art Gallery of Ontario", "Dundas St W", 43.6536, -79.3925),
    ("Kensington Market", "Augusta Ave", 43.6547, -79.4005),
    ("Royal Ontario Museum", "Queen's Park", 43.6677, -79.3948),
    ("University of Toronto", "St. George St", 43.6629, -79.3957),
    ("Queen's Park", "Ontario Legislature", 43.6624, -79.3916),
    ("Toronto Metropolitan University", "Gould St", 43.6577, -79.3788),
    ("Toronto General Hospital", "University Ave", 43.6590, -79.3884),
    ("SickKids Hospital", "University Ave", 43.6573, -79.3873),
    ("St. Michael's Hospital", "Queen St E", 43.6533, -79.3775),
    ("Yorkville", "Bloor St W", 43.6708, -79.3933),
    ("Bloor-Yonge", "Bloor St E", 43.6709, -79.3857),
    ("Casa Loma", "Austin Terrace", 43.6780, -79.4094),
    ("Exhibition Place", "Princes' Blvd", 43.6333, -79.4186),
    ("BMO Field", "Princes' Blvd", 43.6332, -79.4186),
    ("Billy Bishop Airport", "Eireann Quay", 43.6285, -79.3960),
)

_word = re.compile(r"[a-z0-9]+")


def _words(text: str) -> list[str]:
    return _word.findall(text.lower().replace("'", ""))


def _matches(query: list[str], name: str) -> bool:
    words = _words(name)
    return bool(query) and all(any(w.startswith(q) for w in words) for q in query)


def search(query: str, limit: int = 5) -> list[dict[str, Any]]:
    """[{label, detail, lat, lon}] for places and car parks matching `query`, places first."""
    q = _words(query)
    out: list[dict[str, Any]] = []
    for name, area, lat, lon in LANDMARKS:
        if _matches(q, f"{name} {area}") and len(out) < limit:
            out.append({"label": name, "detail": f"{area}, Toronto", "lat": lat, "lon": lon})
    for g in geocache.load_geocache().values():
        if len(out) >= limit:
            break
        if _matches(q, g.address):
            out.append({"label": g.address, "detail": f"Green P car park {g.park_num}", "lat": g.lat, "lon": g.lon})
    return out


def find(query: str) -> tuple[float, float] | None:
    """The best match for a whole typed place, or None."""
    hits = search(query, 1)
    return (hits[0]["lat"], hits[0]["lon"]) if hits else None
