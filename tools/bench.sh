#!/usr/bin/env bash
# Repeatable performance measurements: redecode of a raw trip, then dashboard endpoints cold and warm.
# Usage: tools/bench.sh <sessions folder> <trip id>   (the folder is only read; redecode writes to a temp folder)
set -euo pipefail
sessions="$1"
trip="$2"
repo="$(cd "$(dirname "$0")/.." && pwd)"
dcipher="$repo/.venv/bin/dcipher"
tmp="$(mktemp -d)"
port=$(python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')

/usr/bin/time -f "redecode: %e s, %M KB max RSS" "$dcipher" redecode --defs "$repo/definitions.yaml" \
    --out "$tmp/r.sqlite" "$sessions/$trip.log" >/dev/null

"$dcipher" dash --defs "$repo/definitions.yaml" --out "$sessions" --port "$port" >/dev/null 2>&1 &
server=$!
trap 'kill $server; rm -rf "$tmp"' EXIT
for _ in $(seq 50); do curl -fs "http://127.0.0.1:$port/api/health" >/dev/null && break; sleep 0.1; done
for path in /api/sessions /api/overall "/api/session/$trip/data" "/api/session/$trip/stats" "/api/session/$trip/events"; do
    for run in cold warm; do
        curl -s -o /dev/null -H 'Accept-Encoding: gzip' -w "$path $run %{time_total} s %{size_download} B\n" \
            "http://127.0.0.1:$port$path"
    done
done
