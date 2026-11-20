#!/usr/bin/env bash
# Brings up / tears down the CAN bridge as the SocketCAN interface can0 (slcand).
# LISTEN-ONLY by default (rule: first connection to an unknown bus).
#
#   sudo bench/bridge.sh up [--normal] [/dev/ttyACM0]           # board over USB (dCipher firmware)
#   sudo bench/bridge.sh up [--normal] --wican[=IP:PORT]        # WiCAN Pro, Wi-Fi
#   sudo bench/bridge.sh down
#
# --normal allows transmission. WiCAN: default 192.168.80.1:35000, firmware 4.52
# set to the slcan protocol.
set -euo pipefail
action="${1:-}"; shift || true
mode="-l"   # slcand -l: sends "L" (listen-only) instead of "O"
tty="/dev/ttyACM0"
wican=""
link="${BRIDGE_LINK:-/dev/netcan0}"   # slcand only accepts a path under /dev/
for arg in "$@"; do
    case "$arg" in
        --normal) mode="-o" ;;
        --wican) wican="192.168.80.1:35000" ;;
        --wican=*:*) wican="${arg#--wican=}" ;;
        /dev/*) tty="$arg" ;;
        *) echo "unknown argument: $arg" >&2; exit 2 ;;
    esac
done

open_tcp() {
    command -v socat >/dev/null || { echo "socat missing: sudo apt install socat" >&2; exit 1; }
    rm -f "$link"
    # TCP first: the link only exists once the device is joined.
    socat "tcp:$wican,connect-timeout=5" "pty,link=$link,raw,echo=0" >/dev/null 2>&1 &
    local pid=$!
    for _ in $(seq 1 30); do
        [ -e "$link" ] && return 0
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.2
    done
    kill "$pid" 2>/dev/null || true
    echo "WiCAN unreachable at $wican (its Wi-Fi? slcan protocol?)" >&2
    exit 1
}

case "$action" in
    up)
        modprobe slcan
        modprobe can-isotp
        if [ -n "$wican" ]; then
            open_tcp
            tty="$link"
        fi
        # -s6: 500 kbit/s (the only speed our firmware accepts); -c: "C" on stop;
        # no -t hw: neither the native USB nor TCP has hardware flow control.
        slcand "$mode" -c -s6 "$tty" can0
        for _ in 1 2 3 4 5 6 7 8 9 10; do ip link show can0 >/dev/null 2>&1 && break; sleep 0.2; done
        ip link set can0 txqueuelen 1000 up
        echo "can0 up ($([ "$mode" = -l ] && echo 'listen-only' || echo 'NORMAL: can transmit'))"
        ip -details -brief link show can0
        ;;
    down)
        ip link set can0 down 2>/dev/null || true
        pkill -f "slcand .* can0" || true
        sleep 0.3   # lets slcand send "C" before closing TCP
        pkill -f "socat .*$link" || true
        rm -f "$link"
        echo "can0 down"
        ;;
    *) sed -n '2,10p' "$0"; exit 2 ;;
esac
