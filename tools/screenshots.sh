#!/usr/bin/env bash
# Screenshots of every dashboard page, to compare the interface before and after a change.
# Usage: tools/screenshots.sh <sessions folder> <output folder> [trip id]
# Serves the folder on a free local port with the working tree's code, then drives headless Chrome.
set -euo pipefail
sessions="$1"
out="$2"
repo="$(cd "$(dirname "$0")/.." && pwd)"
trip="${3:-$(ls "$sessions" | sed -n 's/\.sqlite$//p' | grep -v redecode | sort | tail -1)}"
port=$(python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
mkdir -p "$out"
"$repo/.venv/bin/dcipher" dash --defs "$repo/definitions.yaml" --out "$sessions" --port "$port" >/dev/null 2>&1 &
server=$!
trap 'kill $server' EXIT
for _ in $(seq 50); do curl -fs "http://127.0.0.1:$port/api/health" >/dev/null && break; sleep 0.1; done
shoot() { # name, hash, width, height
    google-chrome --headless=new --disable-gpu --hide-scrollbars --window-size="$3,$4" --virtual-time-budget=8000 \
        --screenshot="$out/$1.png" "http://127.0.0.1:$port/#$2" >/dev/null 2>&1
}
for page in dash meas stats diag; do
    shoot "$page" "s=$trip&page=$page&t=300.0" 1920 1080
    shoot "$page-phone" "s=$trip&page=$page&t=300.0" 414 896
done
shoot all "scope=all" 1920 1080
echo "screenshots of $trip in $out"
