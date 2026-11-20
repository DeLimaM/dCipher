#!/usr/bin/env bash
# Builds and flashes the WiCAN Pro over USB (WiCAN on 12 V from the OBD port, USB-C to the laptop: wican.md).
# Usage: firmware/flash.sh [port]   (default: the only /dev/ttyACM* present)
# After a flash, the board reports its firmware to the NAS: `dcipher board status` or device.json show it.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"

port="${1:-}"
if [[ -z "$port" ]]; then
    ports=(/dev/ttyACM*)
    if [[ ${#ports[@]} -ne 1 || ! -e "${ports[0]}" ]]; then
        echo "flash: give the port, found: ${ports[*]}" >&2
        exit 2
    fi
    port="${ports[0]}"
fi
BOARD=wican "$here/idf.sh" build
BOARD=wican exec "$here/idf.sh" -p "$port" flash
