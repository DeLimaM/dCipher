#!/usr/bin/env bash
# Enveloppe d'idf.py : build/ et sdkconfig générés hors de Nextcloud.
# Usage : ./idf.sh build | ./idf.sh -p /dev/ttyACM0 flash | ./idf.sh fullclean
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
build="${XDG_CACHE_HOME:-$HOME/.cache}/voiture-ecu/firmware-build"
: "${IDF_PATH:=$HOME/softs/esp-idf-v6.0.3}"
export IDF_PATH
export IDF_COMPONENT_MANAGER=0 # aucune dépendance gérée : pas de managed_components/
# shellcheck disable=SC1091
. "$IDF_PATH/export.sh" >/dev/null
mkdir -p "$build"
exec idf.py -C "$here" -B "$build" -D SDKCONFIG="$build/sdkconfig" "$@"
