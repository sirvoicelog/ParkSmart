#!/usr/bin/env bash
# Build the ParkSmart website into server/web, so the Pi serves it at http://10.42.0.1:5000
# (no internet needed on the Pi's hotspot). Run from the project folder, on any computer with Node:
#     bash tools/build_pi.sh
# then copy the server/ folder to the Pi. Keeps server/web/map/ (the offline street map).
set -euo pipefail
cd "$(dirname "$0")/.."
(cd client && npm install --no-audit --no-fund && npm run build)
mkdir -p server/web
rm -rf server/web/assets server/web/index.html
cp -r client/dist/. server/web/
echo "Built the website into server/web. Start the server on the Pi with:  python3 -m server.app"
