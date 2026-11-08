#!/usr/bin/env bash
# Monte / démonte le pont CAN en interface SocketCAN can0 (slcand).
# Par défaut en ÉCOUTE SEULE (règle : première connexion à un bus inconnu).
#
#   sudo banc/pont.sh up [--normal] [/dev/ttyACM0]           # Waveshare, USB
#   sudo banc/pont.sh up [--normal] --wican[=IP:PORT]        # WiCAN Pro, Wi-Fi
#   sudo banc/pont.sh down
#
# --normal autorise l'émission. WiCAN : défaut 192.168.80.1:35000, firmware 4.52
# réglé sur le protocole slcan (voir materiel.md).
set -euo pipefail
action="${1:-}"; shift || true
mode="-l"   # slcand -l : envoie « L » (écoute seule) au lieu de « O »
tty="/dev/ttyACM0"
wican=""
lien="${PONT_LIEN:-/dev/netcan0}"   # slcand n'accepte qu'un chemin sous /dev/
for arg in "$@"; do
    case "$arg" in
        --normal) mode="-o" ;;
        --wican) wican="192.168.80.1:35000" ;;
        --wican=*:*) wican="${arg#--wican=}" ;;
        /dev/*) tty="$arg" ;;
        *) echo "unknown argument: $arg" >&2; exit 2 ;;
    esac
done

ouvrir_tcp() {
    command -v socat >/dev/null || { echo "socat missing: sudo apt install socat" >&2; exit 1; }
    rm -f "$lien"
    # TCP en premier : le lien n'existe qu'une fois le boîtier joint.
    socat "tcp:$wican,connect-timeout=5" "pty,link=$lien,raw,echo=0" >/dev/null 2>&1 &
    local pid=$!
    for _ in $(seq 1 30); do
        [ -e "$lien" ] && return 0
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
            ouvrir_tcp
            tty="$lien"
        fi
        # -s6 : 500 kbit/s (seule vitesse acceptée par notre firmware) ; -c : « C » à l'arrêt ;
        # pas de -t hw : ni l'USB natif ni le TCP n'ont de contrôle de flux matériel.
        slcand "$mode" -c -s6 "$tty" can0
        for _ in 1 2 3 4 5 6 7 8 9 10; do ip link show can0 >/dev/null 2>&1 && break; sleep 0.2; done
        ip link set can0 txqueuelen 1000 up
        echo "can0 up ($([ "$mode" = -l ] && echo 'listen-only' || echo 'NORMAL: can transmit'))"
        ip -details -brief link show can0
        ;;
    down)
        ip link set can0 down 2>/dev/null || true
        pkill -f "slcand .* can0" || true
        sleep 0.3   # laisse slcand envoyer « C » avant de couper le TCP
        pkill -f "socat .*$lien" || true
        rm -f "$lien"
        echo "can0 down"
        ;;
    *) sed -n '2,10p' "$0"; exit 2 ;;
esac
