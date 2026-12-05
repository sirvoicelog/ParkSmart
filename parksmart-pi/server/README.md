# ParkSmart server

Flask API that suggests the City of Toronto (Green P) car parks most likely to have a free
space when you arrive. It combines 7 quarters of City occupancy data with live readings from
lot sensor boards. The React client and the lot boards both talk to it.

## Run

The code imports itself as a package (`server.geocache`, `server.sim`, ...), so always run it
**as a module from the folder that contains `server/`**, never as `python3 server/app.py`
(that fails with `ModuleNotFoundError: No module named 'server'`).

```bash
cd path/to/folder-containing-server
python3 -m venv .venv && source .venv/bin/activate     # optional
pip install -r server/requirements.txt                 # flask, requests
python3 -m server.app                                  # http://0.0.0.0:5000
```

It listens on every interface, so the Pi is reachable from the boards, a laptop or a phone at
`http://<pi-ip>:5000`. Check it with:

```bash
curl http://localhost:5000/api/health
```

### Other commands

```bash
python3 -m server.sim "20 Charles St E"                              # suggestions in the terminal
python3 -m server.sim "20 Charles St E" --time "2026-12-05 17:30" -n 3
python3 -m server.sim "43.6685,-79.3850"                             # coordinates: no geocoding call
python3 -m server.fakesensor 5 "2026-12-05 17:30"                    # what a simulated board reports
python3 -m server.geocache --backend nominatim                       # (re)build geocache.json
python3 -m server.geocache --near "20 Charles St E"                  # closest lots to an address
python3 -m server.clean_data                                         # Parking Occupancy.csv -> validated_data.csv
```

## Environment variables

All are optional. Export them before starting the server, e.g. `PORT=8000 python3 -m server.app`.

| Variable | Default | What it does |
|---|---|---|
| `PORT` | `5000` | Port the API listens on. |
| `FLASK_DEBUG` | off | `1` turns on Flask's debug mode and auto-reload. Never on a shared network. |
| `PARKSMART_CORS_ORIGIN` | `*` | Which web origin may call the API from a browser. Set it to the client's address (e.g. `http://192.168.1.50:5173`) to lock it down. |
| `GOOGLE_MAPS_API_KEY` | none | Needed for the Google geocoders: address searches (`?address=`) and `server.geocache` builds. Not needed for coordinate searches or Nominatim. |
| `PARKSMART_BACKEND` | `geocoding` | Geocoder for typed addresses: `geocoding` (Google Geocoding API), `places` (Google Places), or `nominatim` (OpenStreetMap, free, no key, 1 request/second). |
| `PARKSMART_CONTACT` | none | Your email or URL, sent in the User-Agent to Nominatim as its usage policy asks. |
| `PARKSMART_LOT1_HOST` | `192.168.1.51` | IP or hostname of the ESP32-S3 board (car park 1). `fake` makes the lot use simulated data instead. |
| `PARKSMART_LOT2_HOST` | `192.168.1.52` | IP or hostname of the Arduino board (car park 3). `fake` works the same way. |
| `PARKSMART_FAKE_SENSORS` | `1` | `0` turns off the simulated sensors on the lots below. |
| `PARKSMART_FAKE_PARKS` | `5,304,215` | Car park numbers that get a simulated sensor, comma-separated. |

Demo with no hardware and no Google key:

```bash
PARKSMART_LOT1_HOST=fake PARKSMART_LOT2_HOST=fake PARKSMART_BACKEND=nominatim python3 -m server.app
```

## API

Every endpoint is `GET` and returns JSON. Errors come back as `{"error": "..."}` with a 4xx/5xx status.

| Endpoint | Query parameters | Returns |
|---|---|---|
| `/api/health` | none | `{ok, lots, sensors}` |
| `/api/suggestions` | `lat` + `lon`, **or** `address`; optional `time`, `n`, and `from_lat` + `from_lon` (where the driver starts) | `{origin, arrive_at, suggestions: [...]}`, best first by door-to-door time. Each suggestion has `eta_min`, `search_min`, `walk_min`, `walk_m`, `total_min` and `drive_assumed` (no start given: the drive is a flat 10 min for every lot); the top one has `tradeoff`. It also has `node: {kind, lot_id, host, live}`: `kind` is `hardware`, `simulated` or `none` |
| `/api/sensors` | none | `{sensors: [{lot_id, park_num, hardware, host, reachable, occupied, capacity}]}`: every sensor node, asked right now |
| `/api/autocomplete` | `q` (3+ characters), optional `limit` (1–8, default 5) | `{query, results: [{label, detail, lat, lon}]}`: Toronto addresses and places for the search box drop-down, from Photon (OpenStreetMap) |
| `/api/lots` | none | `{lots: [{park_num, address, lat, lon, total_spaces, has_sensor}]}` |
| `/api/lots/<park_num>` | none | `{park_num, address, lat, lon, total_spaces, has_sensor, kind, levels, estimated}`; `kind` is `surface` or `underground` |
| `/api/lots/<park_num>/forecast` | optional `date` (YYYY-MM-DD, default today), `step` (minutes, 15-180, default 60) | `{park_num, date, total_spaces, points: [{time, occupied, free}]}`: expected free spaces through the day |
| `/api/lots/<park_num>/history` | none | `{park_num, address, capacity, records: [{year, quarter, total_spaces, peak_pct}]}` |
| `/api/lots/<park_num>/led` | optional `time` | `{park_num, status, est_free_at_arrival, p_space_available, source}` |

- `time`: arrival time in ISO 8601, e.g. `2026-12-05T17:30`. A time without a UTC offset is read as
  Toronto time. Leave it out for "leaving now".
- `n`: how many lots, 1 to 10 (default 3).
- Coordinates are faster than `address`, which costs one call to the geocoder.

Each suggestion has `park_num, address, lat, lon, distance_m, total_spaces, when, source`
(`live_sensor` | `blended` | `historical`), `data_age_s, eta_min, est_free_now, est_free_at_arrival,
p_space_available` (0-1), `confidence` (0-1), `trend` (`filling` | `steady` | `emptying`), `status`
(`GREEN` | `AMBER` | `RED` | `UNKNOWN`), `score` (expected minutes lost, lower is better) and `reason`.

## Where data comes from and goes

| From / to | When | Data |
|---|---|---|
| `validated_data.csv` (local) | every request | 7 quarters of peak occupancy per lot |
| `geocache.json` (local) | every request | lot coordinates; rebuild with `server.geocache` |
| `http://<board>/status` on the LAN | each search or LED check for a lot with a board | `GET` only; the board replies with its counts |
| Google Geocoding / Places, or Nominatim | only `?address=` searches | the typed address text |

Coordinate searches never leave the local network.

## Sensor boards

A board answers `GET http://<board-ip>/status` with:

```json
{"seq": 1042, "occupied": 412, "capacity": 646, "entries_total": 3120, "exits_total": 2708,
 "last_entry_ago_s": 14, "last_exit_ago_s": 95, "uptime_s": 8123, "status": "ok"}
```

`status` is `ok`, `degraded` or `offline`. Boards have no clock, so they send ages in seconds and
the server timestamps each reply. A board that doesn't answer within 1.5 s is skipped and that lot
falls back to history. To light its own LED, a board polls `GET /api/lots/<park_num>/led` and
uses `status`.

## Files

| File | Role |
|---|---|
| `app.py` | Flask API |
| `sim.py` | the estimate: history + live reading → suggestions |
| `sensors.py` | polls the boards, keeps recent readings for arrival/departure rates |
| `fakesensor.py` | simulated board for lots without hardware |
| `daily_curve.py` | time-of-day occupancy shape |
| `geocache.py` | lot coordinates, address geocoding, nearest-lot search |
| `lot_meta.py` | lot kind and levels: lots of 300+ spaces are treated as underground garages until real facts go in `OVERRIDES` |
| `clean_data.py`, `parser.py`, `data_structs.py` | turn the City CSV into `validated_data.csv` |
| `mapsAPIfetcher.py` | Google Places lookup helper |

## Running the full website on the Pi (no internet)

The Pi's Wi-Fi hotspot has no internet, so the Pi serves the whole website itself.
Phones and laptops join the hotspot and open **http://10.42.0.1:5000**.

1. On a computer with internet, build the website into `server/web`:
   `bash tools/build_pi.sh`
2. Optional, for streets on the map: download the offline Toronto map to
   `server/web/map/toronto.pmtiles` with `bash tools/make_offline_map.sh`
   (needs the `pmtiles` tool, see the script). Without it the map is dark with markers only.
3. Copy the `server/` folder to the Pi and run `python3 -m server.app` as before.

What works with no internet: live sensor counts, rankings, forecasts, tapping the map to search,
and searching car park addresses or well-known places (`server/offline_places.py`).
Typing any other street address needs internet. Phones won't share their location with a plain
`http://` page, so **Set start** asks you to tap the map where you are driving from.
The Pi's original one-file page is still at http://10.42.0.1:5000/prototype.
