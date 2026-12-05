#!/usr/bin/env bash
# idf.py wrapper for the WiCAN Pro: build/ and sdkconfig generated outside Nextcloud.
# Usage: ./idf.sh build | ./idf.sh -p /dev/ttyACM0 flash | ./idf.sh fullclean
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
# Key that signs the images (updates over the air): outside the repository and Nextcloud, never displayed.
key="${DCIPHER_SIGNING_KEY:-$HOME/.config/voiture-ecu/firmware-signing.pem}"
if [[ ! -r "$key" ]]; then
    echo "idf.sh: signing key missing ($key); create it once with:" >&2
    echo "  (umask 077; espsecure generate-signing-key --version 2 --scheme rsa3072 \"$key\")" >&2
    echo "then keep a copy: without it, updates over the air stop until a flash over USB with a new key" >&2
    exit 2
fi
mkdir -p "$build"
printf 'CONFIG_SECURE_BOOT_SIGNING_KEY="%s"\n' "$key" > "$build/sdkconfig.signing"
# A change of the defaults rebuilds sdkconfig: an existing one keeps its old values over new defaults.
stamp="$(cat "$here/sdkconfig.defaults" "$build/sdkconfig.signing" | sha256sum | cut -c1-16)"
if [[ "$(cat "$build/sdkconfig.stamp" 2>/dev/null)" != "$stamp" ]]; then
    rm -f "$build/sdkconfig"
    echo "$stamp" > "$build/sdkconfig.stamp"
fi
exec idf.py -C "$here" -B "$build" -D SDKCONFIG="$build/sdkconfig" \
    -D SDKCONFIG_DEFAULTS="$here/sdkconfig.defaults;$build/sdkconfig.signing" "$@"
