#!/usr/bin/env bash
# Download a street map of Toronto for the Pi, so the map shows streets with no internet.
# Run on a computer WITH internet (not the Pi's hotspot), from the project folder:
#     bash tools/make_offline_map.sh
# Needs the `pmtiles` command: https://github.com/protomaps/go-pmtiles/releases
# (download the file for your system, unzip it, and put `pmtiles` on your PATH or in this folder).
# Result: server/web/map/toronto.pmtiles (about 30-60 MB). Copy it to the same place on the Pi.
set -euo pipefail
cd "$(dirname "$0")/.."
PMTILES=$(command -v pmtiles || echo ./pmtiles)
# Protomaps publishes a fresh OpenStreetMap build every day; use the newest one that exists.
for i in $(seq 0 10); do
  day=$(date -u -d "-$i day" +%Y%m%d 2>/dev/null || date -u -v-"$i"d +%Y%m%d)
  if curl -sfI "https://build.protomaps.com/$day.pmtiles" >/dev/null; then break; fi
done
mkdir -p server/web/map
# The City of Toronto, down to street level (zoom 15; the map zooms closer by enlarging those).
"$PMTILES" extract "https://build.protomaps.com/$day.pmtiles" server/web/map/toronto.pmtiles \
  --bbox=-79.645,43.575,-79.11,43.86 --maxzoom=15
ls -lh server/web/map/toronto.pmtiles
