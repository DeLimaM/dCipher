#!/usr/bin/env bash
# Deploys the working tree to the NAS in one command, without sudo:
#   checks (make check), copy of the previous code, rsync, owner 568, app.redeploy, health check of both services
#   (the build they report must be the one just copied). On failure, the previous code is put back and redeployed.
# Usage: deploy/nas/deploy.sh [--skip-checks]   |   deploy/nas/deploy.sh --rollback
# Environment: DCIPHER_SSH (ssh host, default nas), DCIPHER_NAS_IP (address for the health checks).
set -euo pipefail

ssh_host="${DCIPHER_SSH:-nas}"
nas_ip="${DCIPHER_NAS_IP:-100.99.89.56}"
root=/mnt/apps/dCipher
repo="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"

remote() { ssh -o BatchMode=yes "$ssh_host" "$@"; }

own_and_redeploy() {
    remote "midclt call -j filesystem.chown '{\"path\": \"$root/src\", \"uid\": 568, \"gid\": 568, \"options\": {\"recursive\": true}}' >/dev/null 2>&1 &&
            midclt call -j app.redeploy dcipher >/dev/null 2>&1"
}

# Prints the build reported by a service, empty if it does not answer.
build_of() {
    curl -fsS --max-time 3 "http://$nas_ip:$1/api/health" 2>/dev/null |
        python3 -c 'import json, sys; print(json.load(sys.stdin).get("build", ""))' 2>/dev/null || true
}

# Waits until both services report `$1` (60 s at most).
wait_for() {
    for _ in $(seq 60); do
        if [[ "$(build_of 30131)" == "$1" && "$(build_of 30130)" == "$1" ]]; then
            return 0
        fi
        sleep 1
    done
    return 1
}

rollback() {
    echo "deploy: putting the previous code back" >&2
    remote "test -d $root/src.prev && rm -rf $root/src.failed && mv $root/src $root/src.failed && mv $root/src.prev $root/src"
    own_and_redeploy
    previous="$(remote "cat $root/src/BUILD 2>/dev/null || echo dev")"
    wait_for "$previous" && echo "deploy: back to $previous" >&2
}

if [[ "${1:-}" == "--rollback" ]]; then
    rollback
    exit 0
fi

cd "$repo"
if [[ "${1:-}" != "--skip-checks" ]]; then
    make -s check
fi
build="$(git describe --always --dirty)"
start=$SECONDS

remote "rm -rf $root/src.prev && cp -a $root/src $root/src.prev"
# Exit code 23: the dataset root's date belongs to root, nothing else is affected.
rsync -a --delete --chmod=D770,F660 --no-owner --no-group \
    --exclude .git --exclude .venv --exclude __pycache__ --exclude '*.egg-info' --exclude BUILD \
    ./ "$ssh_host:$root/src/" || [[ $? -eq 23 ]]
echo "$build" | remote "cat > $root/src/BUILD"
own_and_redeploy

if wait_for "$build"; then
    echo "deploy: $build running on the NAS ($((SECONDS - start)) s)"
else
    echo "deploy: $build did not come up" >&2
    rollback
    exit 1
fi
