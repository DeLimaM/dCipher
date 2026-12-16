#!/usr/bin/env bash
# Builds, has the NAS sign (sign.sh) and flashes the WiCAN Pro over USB (WiCAN on 12 V from the OBD port, USB-C to the
# laptop: wican.md).
# Usage: firmware/flash.sh [port]
# Without a port: the board's bridge, asked of the MediaNav key after the build (tools/usb_bridge.py).
# After a flash, the board reports its firmware to the NAS: `dcipher board status` or device.json show it.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
build="${DCIPHER_FW_BUILD:-${XDG_CACHE_HOME:-$HOME/.cache}/voiture-ecu/firmware-build-wican${DCIPHER_ROLLBACK_TEST:+-rbtest}}" # as idf.sh
: "${IDF_PATH:=$HOME/softs/esp-idf-v6.0.3}"

port="${1:-}"
"$here/idf.sh" build
"$here/sign.sh" "$build/slcan_bridge.bin" "$build/slcan_bridge-signed.bin"
sed 's/slcan_bridge\.bin/slcan_bridge-signed.bin/' "$build/flash_args" >"$build/flash_args_signed"
# shellcheck disable=SC1091
. "$IDF_PATH/export.sh" >/dev/null
if [[ -z "$port" ]]; then
    port="$(python3 -I "$here/tools/usb_bridge.py")"
fi
# esptool right after the bridge appears, with no build step in between: the bridge gives the board back to the key
# after 3 s without SOF, and an unopened port may be autosuspended.
cd "$build"
exec python -m esptool --chip esp32s3 -p "$port" -b 460800 --before default-reset --after hard-reset \
    write-flash @flash_args_signed
