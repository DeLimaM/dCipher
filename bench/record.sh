#!/usr/bin/env bash
# Starts a recording on the car: finds the board, brings up can0, opens the dashboard,
# records until Ctrl-C, then closes the bridge. Real transmission (whitelisted reads):
# to be run by me, never by Claude. `dcipher` alias in ~/.zshrc: without arguments, records;
# with arguments (`dcipher sync`, `dcipher dash`…), passes them unchanged to the dcipher command.
set -uo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
bridge="${RECORD_BRIDGE:-$here/bridge.sh}"
logger="${RECORD_LOGGER:-$here/../.venv/bin/dcipher}"

[ "$#" -eq 0 ] || exec "$logger" "$@"
tty_sys="${RECORD_TTY_SYS:-/sys/class/tty}"
attempts="${RECORD_ATTEMPTS:-150}" # 2 s between attempts: the board can be plugged in after the start
port="${RECORD_PORT:-8765}"
dash_pid=""
up=""

pause() { read -r -p "$1" _ || true; }

find_board() {
    local entry vendor
    for entry in "$tty_sys"/ttyACM*; do
        [ -e "$entry/device/../idVendor" ] || continue
        vendor="$(cat "$entry/device/../idVendor" 2>/dev/null)"
        if [ "$vendor" = "303a" ]; then # Espressif: the board's native USB (dCipher firmware)
            echo "/dev/${entry##*/}"
            return 0
        fi
    done
    return 1
}

close_bridge() {
    [ -n "$dash_pid" ] && kill "$dash_pid" 2>/dev/null
    dash_pid=""
    if [ -n "$up" ]; then
        up=""
        echo
        echo "Closing the bridge (may ask for your password after a long trip):"
        sudo "$bridge" down
    fi
}
trap close_bridge EXIT
trap 'exit 130' TERM HUP

echo "=== Car recording ==="
echo
board=""
for ((i = 0; i < attempts; i++)); do
    if board="$(find_board)"; then
        break
    fi
    [ "$i" -eq 0 ] && echo "Board not found: plug in the USB. Waiting…"
    sleep "${RECORD_WAIT:-2}"
done
if [ -z "$board" ]; then
    echo "FAILED: board still not found."
    pause "Enter to close. "
    exit 1
fi
echo "Board found on $board."
echo
echo "Before continuing: OBD plug fully seated, ENGINE RUNNING, cable away from the pedals."
pause "Enter when ready, before driving. "

sudo "$bridge" down >/dev/null 2>&1 # possible previous session
if ! sudo "$bridge" up --normal "$board"; then
    echo "FAILED: could not bring up can0."
    pause "Enter to close. "
    exit 1
fi
up=1

if ! (exec 3<>"/dev/tcp/127.0.0.1/$port") 2>/dev/null; then
    "$logger" dash --port "$port" >/dev/null 2>&1 &
    dash_pid=$!
    sleep 1
fi
xdg-open "http://127.0.0.1:$port/" >/dev/null 2>&1 &

echo
echo "Recording. Hands off while driving."
echo "Once parked: Ctrl-C in this window, and only close it at the end."
echo
trap ':' INT # Ctrl-C only stops the recording: closing the bridge must follow
"$logger" record --iface can0 --transmit-on-real-bus --no-uds
result=$?
trap - INT
if [ "$result" -ne 0 ]; then
    echo
    echo "Recording stopped with an error ($result): see the message above."
fi
close_bridge
echo
echo "Done. The trip is in ~/.local/share/voiture-ecu/sessions/."
echo
echo "Sending finished trips to the NAS:"
"$logger" sync || echo "Not finished: it will be retried automatically."
pause "Enter to close. "
exit "$result"
