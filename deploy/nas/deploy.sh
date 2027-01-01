#!/usr/bin/env bash
# Deploys the working tree to the NAS in one command, without sudo:
#   checks (make check), copy of the previous code, rsync, owner 568, then app.update if compose.yaml differs from
#   the running app (app.redeploy otherwise), health check of both services (the build they report must be the one
#   just copied, also through the reverse proxy). On failure, the previous code and compose are put back.
# Usage: deploy/nas/deploy.sh [--skip-checks]   |   deploy/nas/deploy.sh --rollback
# Environment: DCIPHER_SSH (ssh host, default nas).
# Addresses: config/network.env on the NAS (NAS_TAILNET_IP, NAS_LAN_IP, LAN, PROXY_NETWORK, DASHBOARD_NAME). An empty
# DASHBOARD_NAME: no reverse proxy to check.
set -euo pipefail

ssh_host="${DCIPHER_SSH:-nas}"
root=/mnt/apps/dCipher
repo="$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"

remote() { ssh -o BatchMode=yes "$ssh_host" "$@"; }

network="$(remote "cat $root/config/network.env")"
setting() { sed -n "s/^$1=//p" <<<"$network"; }
nas_ip="$(setting NAS_TAILNET_IP)"
dashboard="$(setting DASHBOARD_NAME)"

# Owner 568, then the app restarted on the code in src: app.update with src's compose.yaml if it differs from the
# running one (the update recreates the containers), app.redeploy otherwise.
own_and_redeploy() {
    remote "midclt call -j filesystem.chown '{\"path\": \"$root/src\", \"uid\": 568, \"gid\": 568, \"options\": {\"recursive\": true}}' >/dev/null 2>&1"
    remote "python3 - $root/src/deploy/nas/compose.yaml $root/config/network.env" <<'PY'
import json, string, subprocess, sys, yaml

def midclt(*args):
    return subprocess.run(["midclt", "call", *args], check=True, capture_output=True, text=True).stdout

settings = dict(line.strip().split("=", 1) for line in open(sys.argv[2], encoding="utf-8") if "=" in line)
text = string.Template(open(sys.argv[1], encoding="utf-8").read()).substitute(settings)
if yaml.safe_load(text) == json.loads(midclt("app.config", "dcipher")):
    midclt("-j", "app.redeploy", "dcipher")
else:
    print("deploy: compose.yaml changed, app.update", file=sys.stderr)
    midclt("-j", "app.update", "dcipher", json.dumps({"custom_compose_config_string": text}))
PY
}

# Prints the build reported by a service, empty if it does not answer.
build_of() {
    curl -fsS --max-time 3 "http://$nas_ip:$1/api/health" 2>/dev/null |
        python3 -c 'import json, sys; print(json.load(sys.stdin).get("build", ""))' 2>/dev/null || true
}

# Build reported by the dashboard behind the reverse proxy; `$1` itself when not checked.
public_build_of() {
    if [[ -z "$dashboard" ]]; then
        echo "$1"
        return
    fi
    curl -fsS --max-time 3 "https://$dashboard/api/health" 2>/dev/null |
        python3 -c 'import json, sys; print(json.load(sys.stdin).get("build", ""))' 2>/dev/null || true
}

# Waits until both services, and the dashboard through the proxy, report `$1` (90 s at most).
wait_for() {
    for _ in $(seq 90); do
        if [[ "$(build_of 30131)" == "$1" && "$(build_of 30130)" == "$1" && "$(public_build_of "$1")" == "$1" ]]; then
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
# Folder dates are not copied: the folders belong to 568 after the chown. Exit code 23: the dataset root's date
# belongs to root, nothing else is affected.
rsync -a --omit-dir-times --delete --chmod=D770,F660 --no-owner --no-group \
    --exclude .git --exclude .venv --exclude __pycache__ --exclude '*.egg-info' --exclude '.*_cache' --exclude node_modules --exclude BUILD \
    ./ "$ssh_host:$root/src/" || [[ $? -eq 23 ]]
echo "$build" | remote "cat > $root/src/BUILD"

if own_and_redeploy && wait_for "$build"; then
    echo "deploy: $build running on the NAS ($((SECONDS - start)) s)"
else
    echo "deploy: $build did not come up" >&2
    rollback
    exit 1
fi
