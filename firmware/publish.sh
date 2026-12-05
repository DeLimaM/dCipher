#!/usr/bin/env bash
# Offers the firmware to the board over the air: builds, checks the signature, then copies the image to the NAS
# (<data>/firmware/dcipher.bin, served by GET /api/firmware). The board installs it on its next connection, over any
# network, if its version differs from the running one (firmware/main/ota.c).
# Usage: firmware/publish.sh   (PROJECT_VER of firmware/CMakeLists.txt raised first)
# Environment: DCIPHER_SSH (ssh host, default nas), DCIPHER_SIGNING_KEY, DCIPHER_ROLLBACK_TEST (as idf.sh).
# Withdraw: ssh nas rm /mnt/apps/dCipher/data/firmware/dcipher.bin
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
ssh_host="${DCIPHER_SSH:-nas}"
key="${DCIPHER_SIGNING_KEY:-$HOME/.config/voiture-ecu/firmware-signing.pem}"
build="${DCIPHER_FW_BUILD:-$HOME/.cache/voiture-ecu/firmware-build-wican${DCIPHER_ROLLBACK_TEST:+-rbtest}}"
target=/mnt/apps/dCipher/data/firmware

"$here/idf.sh" build
image="$build/slcan_bridge.bin"
idf_path="${IDF_PATH:-$HOME/softs/esp-idf-v6.0.3}"
(. "$idf_path/export.sh" >/dev/null 2>&1 && espsecure verify-signature --version 2 --keyfile "$key" "$image" >/dev/null) || {
    echo "publish: $image is not signed with $key" >&2
    exit 1
}
version="$(python3 -c 'import sys; d=open(sys.argv[1],"rb").read(); print(d[48:80].split(b"\0")[0].decode())' "$image")"

remote() { ssh -o BatchMode=yes "$ssh_host" "$@"; }
remote "mkdir -p $target"
# Copied next to it then renamed: the NAS never serves a half-written image.
scp -q "$image" "$ssh_host:$target/.dcipher.bin.new"
remote "chmod 660 $target/.dcipher.bin.new && mv -f $target/.dcipher.bin.new $target/dcipher.bin"
remote "midclt call -j filesystem.chown '{\"path\": \"$target\", \"uid\": 568, \"gid\": 568, \"options\": {\"recursive\": true}}' >/dev/null 2>&1" || true
echo "publish: $version offered to the board ($(stat -c %s "$image") bytes)"
