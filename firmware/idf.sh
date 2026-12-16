#!/usr/bin/env bash
# idf.py wrapper for the WiCAN Pro: build/ and sdkconfig generated outside Nextcloud. The image it builds is not signed
# (sign.sh).
# Usage: ./idf.sh build | ./idf.sh fullclean (flash: flash.sh)
# DCIPHER_ROLLBACK_TEST=1: the rollback test image (CMakeLists.txt), in a build directory of its own.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
cache="${XDG_CACHE_HOME:-$HOME/.cache}/voiture-ecu"
build="${DCIPHER_FW_BUILD:-$cache/firmware-build-wican${DCIPHER_ROLLBACK_TEST:+-rbtest}}"
: "${IDF_PATH:=$HOME/softs/esp-idf-v6.0.3}"
export IDF_PATH
export IDF_COMPONENT_MANAGER=0 # no managed dependency: no managed_components/
# shellcheck disable=SC1091
. "$IDF_PATH/export.sh" >/dev/null
mkdir -p "$build"
# A change of the defaults rebuilds sdkconfig: an existing one keeps its old values over new defaults.
stamp="$(sha256sum <"$here/sdkconfig.defaults" | cut -c1-16)"
if [[ "$(cat "$build/sdkconfig.stamp" 2>/dev/null)" != "$stamp" ]]; then
    rm -f "$build/sdkconfig"
    echo "$stamp" > "$build/sdkconfig.stamp"
fi
exec idf.py -C "$here" -B "$build" -D SDKCONFIG="$build/sdkconfig" \
    -D SDKCONFIG_DEFAULTS="$here/sdkconfig.defaults" "$@"
