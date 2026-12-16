#!/usr/bin/env bash
# Signs a firmware image on the NAS: the private key never leaves it. The image goes to the NAS on standard input, its
# RSA-3072 signature comes back, espsecure assembles both and checks the result against signing-key.pub.pem: a NAS that
# signs with another key is refused here, not by the board.
# Usage: firmware/sign.sh <unsigned image> <signed image>
# Environment: DCIPHER_SSH (ssh host, default nas), DCIPHER_NAS_ROOT (default /mnt/apps/dCipher);
#   DCIPHER_SIGNING_KEY: private key file to sign with here instead, when the NAS is lost.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
image="$1" signed="$2"
ssh_host="${DCIPHER_SSH:-nas}"
key="${DCIPHER_NAS_ROOT:-/mnt/apps/dCipher}/keys/firmware-signing.pem"
public="$here/signing-key.pub.pem"
: "${IDF_PATH:=$HOME/softs/esp-idf-v6.0.3}"
export IDF_PATH
# shellcheck disable=SC1091
. "$IDF_PATH/export.sh" >/dev/null 2>&1

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
pss=(-sigopt rsa_padding_mode:pss -sigopt rsa_pss_saltlen:32 -sigopt rsa_mgf1_md:sha256)
if [[ -n "${DCIPHER_SIGNING_KEY:-}" ]]; then
    openssl dgst -sha256 -sign "$DCIPHER_SIGNING_KEY" "${pss[@]}" <"$image" >"$work/signature"
else
    ssh -o BatchMode=yes "$ssh_host" openssl dgst -sha256 -sign "$key" "${pss[@]}" <"$image" >"$work/signature"
fi
# --skip-padding: the build already pads the image to a whole sector; the signature covers exactly what was sent.
if ! espsecure sign-data --version 2 --skip-padding --pub-key "$public" --signature "$work/signature" \
    --output "$work/signed" "$image" >"$work/log" 2>&1 ||
    ! espsecure verify-signature --version 2 --keyfile "$public" "$work/signed" >>"$work/log" 2>&1; then
    cat "$work/log" >&2
    echo "sign: the signature of $image does not match $public" >&2
    exit 1
fi
mv -f "$work/signed" "$signed"
