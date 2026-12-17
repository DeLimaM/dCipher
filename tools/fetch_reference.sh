#!/usr/bin/env bash
# Copies from the NAS the real trips that tests/reception/test_reference_trips.py replays, kept out of the repository.
# The NAS keeps them, under these names, in <root>/reference-trips.
# Usage: tools/fetch_reference.sh
# Environment: DCIPHER_SSH (ssh host, default nas), DCIPHER_NAS_ROOT (default /mnt/apps/dCipher),
#   DCIPHER_REFERENCE_TRIPS (local folder).
set -euo pipefail
folder="${DCIPHER_REFERENCE_TRIPS:-$HOME/.cache/voiture-ecu/reference-trips}"
mkdir -p "$folder"
rsync -a --no-owner --no-group "${DCIPHER_SSH:-nas}:${DCIPHER_NAS_ROOT:-/mnt/apps/dCipher}/reference-trips/" "$folder/"
ls "$folder"
