#!/usr/bin/env bash
# idf.py wrapper for the WiCAN Pro: build/ and sdkconfig generated outside Nextcloud.
# Usage: ./idf.sh build | ./idf.sh -p /dev/ttyACM0 flash | ./idf.sh fullclean
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
cache="${XDG_CACHE_HOME:-$HOME/.cache}/voiture-ecu"
build="$cache/firmware-build-wican"
: "${IDF_PATH:=$HOME/softs/esp-idf-v6.0.3}"
export IDF_PATH
export IDF_COMPONENT_MANAGER=0 # no managed dependency: no managed_components/
# shellcheck disable=SC1091
. "$IDF_PATH/export.sh" >/dev/null
mkdir -p "$build"
exec idf.py -C "$here" -B "$build" -D SDKCONFIG="$build/sdkconfig" -D SDKCONFIG_DEFAULTS="sdkconfig.defaults" "$@"
