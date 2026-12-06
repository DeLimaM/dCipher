#!/usr/bin/env bash
# Builds and flashes the WiCAN Pro over USB (WiCAN on 12 V from the OBD port, USB-C to the laptop: wican.md).
# Usage: firmware/flash.sh [port]
# Without a port: the board's bridge, asked of the MediaNav key after the build if needed (tools/usb_bridge.py).
# After a flash, the board reports its firmware to the NAS: `dcipher board status` or device.json show it.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"

port="${1:-}"
"$here/idf.sh" build
if [[ -z "$port" ]]; then
    # After the build: the bridge gives the board back to the key once the laptop stops talking to it.
    port="$(python3 -I "$here/tools/usb_bridge.py")"
fi
exec "$here/idf.sh" -p "$port" flash
