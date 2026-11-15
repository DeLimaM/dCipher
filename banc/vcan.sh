#!/usr/bin/env bash
# Creates vcan0 (the bench's virtual bus) and loads can-isotp. Run with sudo.
# Not persistent: run again after a reboot.
set -euo pipefail
modprobe vcan
modprobe can-isotp
if ! ip link show vcan0 >/dev/null 2>&1; then
    ip link add dev vcan0 type vcan
fi
ip link set vcan0 up
ip -details -brief link show vcan0
