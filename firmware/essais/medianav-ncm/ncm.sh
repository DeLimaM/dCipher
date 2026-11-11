#!/usr/bin/env bash
# Enveloppe d'idf.py pour la sonde NCM : build/ et sdkconfig hors de Nextcloud.
# Usage : ./ncm.sh build | ./ncm.sh -p /dev/ttyACM0 flash
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
build="${XDG_CACHE_HOME:-$HOME/.cache}/voiture-ecu/firmware-build-ncm"
: "${IDF_PATH:=$HOME/softs/esp-idf-v6.0.3}"
export IDF_PATH
export IDF_COMPONENT_MANAGER=0 # composants dans ~/.cache/voiture-ecu/components, pas de managed_components/
# shellcheck disable=SC1091
. "$IDF_PATH/export.sh" >/dev/null
mkdir -p "$build"
exec idf.py -C "$here" -B "$build" -D SDKCONFIG="$build/sdkconfig" -D SDKCONFIG_DEFAULTS="sdkconfig.defaults" "$@"
