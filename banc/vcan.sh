#!/usr/bin/env bash
# Crée vcan0 (bus virtuel du banc) et charge can-isotp. À lancer avec sudo.
# Non persistant : à relancer après un redémarrage.
set -euo pipefail
modprobe vcan
modprobe can-isotp
if ! ip link show vcan0 >/dev/null 2>&1; then
    ip link add dev vcan0 type vcan
fi
ip link set vcan0 up
ip -details -brief link show vcan0
