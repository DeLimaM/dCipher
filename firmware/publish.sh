#!/usr/bin/env bash
# Offers the firmware to the board over the air: builds, has the NAS sign the image (sign.sh), then copies it to the NAS
# (<data>/firmware/dcipher.bin, served by GET /api/firmware). The board installs it on its next connection, over any
# network, if its version differs from the running one (firmware/main/ota.c). The image it replaces stays next to it
# (dcipher.prev.bin).
# Usage: firmware/publish.sh              (PROJECT_VER of firmware/CMakeLists.txt raised first)
#        firmware/publish.sh --previous   the replaced image offered again, without a build; twice: back to the newest
# Environment: DCIPHER_SSH (ssh host, default nas), DCIPHER_NAS_ROOT, DCIPHER_SIGNING_KEY (sign.sh),
#   DCIPHER_ROLLBACK_TEST (idf.sh).
# Withdraw: ssh nas rm /mnt/apps/dCipher/data/firmware/dcipher.bin
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
ssh_host="${DCIPHER_SSH:-nas}"
build="${DCIPHER_FW_BUILD:-$HOME/.cache/voiture-ecu/firmware-build-wican${DCIPHER_ROLLBACK_TEST:+-rbtest}}"
target="${DCIPHER_NAS_ROOT:-/mnt/apps/dCipher}/data/firmware"

remote() { ssh -o BatchMode=yes "$ssh_host" "$@"; }
# Version written in an application image (esp_app_desc_t), read on standard input.
version_of() { python3 -c 'import sys; print(sys.stdin.buffer.read(80)[48:].split(b"\0")[0].decode())'; }
own() {
    remote "midclt call -j filesystem.chown '{\"path\": \"$target\", \"uid\": 568, \"gid\": 568, \"options\": {\"recursive\": true}}' >/dev/null 2>&1" || true
}

if [[ "${1:-}" == "--previous" ]]; then
    # A copy then a rename: the NAS never serves a half-written image, nor none at all.
    remote "cd $target && test -f dcipher.prev.bin && cp dcipher.bin .dcipher.swap && cp dcipher.prev.bin .dcipher.bin.new &&
        chmod 660 .dcipher.swap .dcipher.bin.new && mv -f .dcipher.bin.new dcipher.bin && mv -f .dcipher.swap dcipher.prev.bin" || {
        echo "publish: no previous image on the NAS" >&2
        exit 1
    }
    own
    echo "publish: $(remote "head -c 80 $target/dcipher.bin" | version_of) offered to the board again"
    exit 0
fi

"$here/idf.sh" build
image="$build/slcan_bridge-signed.bin"
"$here/sign.sh" "$build/slcan_bridge.bin" "$image"
version="$(version_of <"$image")"

remote "mkdir -p $target && cat > $target/.dcipher.bin.new" <"$image"
# Publishing the same image twice keeps the previous one.
remote "cd $target && chmod 660 .dcipher.bin.new && if test -f dcipher.bin && ! cmp -s dcipher.bin .dcipher.bin.new; then
    cp dcipher.bin .dcipher.prev.new && chmod 660 .dcipher.prev.new && mv -f .dcipher.prev.new dcipher.prev.bin; fi &&
    mv -f .dcipher.bin.new dcipher.bin"
own
echo "publish: $version offered to the board ($(stat -c %s "$image") bytes)"
