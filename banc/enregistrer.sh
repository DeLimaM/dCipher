#!/usr/bin/env bash
# Lance un enregistrement sur la voiture : retrouve la carte, monte can0, ouvre le tableau de bord,
# enregistre jusqu'à Ctrl-C, puis referme le pont. Émission réelle (lectures de la liste blanche) :
# à lancer par moi, jamais par Claude. Alias `dcipher` dans ~/.zshrc : sans argument, enregistre ;
# avec des arguments (`dcipher sync`, `dcipher dash`…), les passe tels quels à la commande dcipher.
set -uo pipefail

ici="$(cd "$(dirname "$0")" && pwd)"
pont="${ENREG_PONT:-$ici/pont.sh}"
logger="${ENREG_LOGGER:-$ici/../.venv/bin/dcipher}"
[ -x "$logger" ] || [ -n "${ENREG_LOGGER:-}" ] || logger="$ici/../.venv/bin/ecu-logger" # venv pas encore réinstallé
[ "$#" -eq 0 ] || exec "$logger" "$@"
tty_sys="${ENREG_TTY_SYS:-/sys/class/tty}"
essais="${ENREG_ESSAIS:-150}" # 2 s entre chaque essai : la carte peut être branchée après le lancement
port="${ENREG_PORT:-8765}"
dash_pid=""
monte=""

pause() { read -r -p "$1" _ || true; }

trouver_carte() {
    local entree vendeur
    for entree in "$tty_sys"/ttyACM*; do
        [ -e "$entree/device/../idVendor" ] || continue
        vendeur="$(cat "$entree/device/../idVendor" 2>/dev/null)"
        if [ "$vendeur" = "303a" ]; then # Espressif, la carte Waveshare
            echo "/dev/${entree##*/}"
            return 0
        fi
    done
    return 1
}

fermer() {
    [ -n "$dash_pid" ] && kill "$dash_pid" 2>/dev/null
    dash_pid=""
    if [ -n "$monte" ]; then
        monte=""
        echo
        echo "Closing the bridge (may ask for your password after a long trip):"
        sudo "$pont" down
    fi
}
trap fermer EXIT
trap 'exit 130' TERM HUP

echo "=== Car recording ==="
echo
carte=""
for ((i = 0; i < essais; i++)); do
    if carte="$(trouver_carte)"; then
        break
    fi
    [ "$i" -eq 0 ] && echo "Board not found: plug in the USB. Waiting…"
    sleep "${ENREG_ATTENTE:-2}"
done
if [ -z "$carte" ]; then
    echo "FAILED: board still not found."
    pause "Enter to close. "
    exit 1
fi
echo "Board found on $carte."
echo
echo "Before continuing: OBD plug fully seated, ENGINE RUNNING, cable away from the pedals."
pause "Enter when ready, before driving. "

sudo "$pont" down >/dev/null 2>&1 # ancienne session éventuelle
if ! sudo "$pont" up --normal "$carte"; then
    echo "FAILED: could not bring up can0."
    pause "Enter to close. "
    exit 1
fi
monte=1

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
trap ':' INT # Ctrl-C n'arrête que l'enregistrement : la fermeture du pont doit suivre
"$logger" record --iface can0 --transmit-on-real-bus --no-uds
resultat=$?
trap - INT
if [ "$resultat" -ne 0 ]; then
    echo
    echo "Recording stopped with an error ($resultat): see the message above."
fi
fermer
echo
echo "Done. The trip is in ~/.local/share/voiture-ecu/sessions/."
echo
echo "Sending finished trips to the NAS:"
"$logger" sync || echo "Not finished: it will be retried automatically."
pause "Enter to close. "
exit "$resultat"
