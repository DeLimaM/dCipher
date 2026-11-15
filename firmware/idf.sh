#!/usr/bin/env bash
# idf.py wrapper: build/ and sdkconfig generated outside Nextcloud, one folder per board.
# Usage: ./idf.sh build | ./idf.sh -p /dev/ttyACM0 flash | ./idf.sh fullclean
#        BOARD=wican ./idf.sh build   (WiCAN Pro; default: BOARD=waveshare)
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
cache="${XDG_CACHE_HOME:-$HOME/.cache}/voiture-ecu"
case "${BOARD:-waveshare}" in
waveshare)
    build="$cache/firmware-build"
    defaults="sdkconfig.defaults"
    ;;
wican)
    build="$cache/firmware-build-wican"
    defaults="sdkconfig.defaults;sdkconfig.wican"
    ;;
*)
    echo "BOARD inconnu : ${BOARD} (waveshare ou wican)" >&2
    exit 2
    ;;
esac
: "${IDF_PATH:=$HOME/softs/esp-idf-v6.0.3}"
export IDF_PATH
export IDF_COMPONENT_MANAGER=0 # no managed dependency: no managed_components/
# shellcheck disable=SC1091
. "$IDF_PATH/export.sh" >/dev/null
mkdir -p "$build"
exec idf.py -C "$here" -B "$build" -D SDKCONFIG="$build/sdkconfig" -D SDKCONFIG_DEFAULTS="$defaults" "$@"
