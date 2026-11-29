#!/usr/bin/env bash
# idf.py wrapper for the MediaNav key: build/ and sdkconfig outside Nextcloud.
# Usage: ./key.sh build | ./key.sh -p /dev/ttyACM0 flash | KEY_READ_ONLY=1 ./key.sh build
# KEY_READ_ONLY is passed on every call: CMake keeps a -D value in its cache, so a plain build would stay read only.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
build="${XDG_CACHE_HOME:-$HOME/.cache}/voiture-ecu/medianav-key-build"
: "${IDF_PATH:=$HOME/softs/esp-idf-v6.0.3}"
export IDF_PATH
export IDF_COMPONENT_MANAGER=0 # tinyusb in ~/.cache/voiture-ecu/components, no managed_components/
# shellcheck disable=SC1091
. "$IDF_PATH/export.sh" >/dev/null
mkdir -p "$build"
# A change of the defaults rebuilds sdkconfig: an existing one keeps its old values over new defaults.
stamp="$(sha256sum < "$here/sdkconfig.defaults" | cut -c1-16)"
if [[ "$(cat "$build/sdkconfig.stamp" 2>/dev/null)" != "$stamp" ]]; then
    rm -f "$build/sdkconfig"
    echo "$stamp" > "$build/sdkconfig.stamp"
fi
exec idf.py -C "$here" -B "$build" -D SDKCONFIG="$build/sdkconfig" -D SDKCONFIG_DEFAULTS="$here/sdkconfig.defaults" \
    -D KEY_READ_ONLY="${KEY_READ_ONLY:-0}" "$@"
