#!/usr/bin/env python3
"""Regain control of a WiCAN Pro whose firmware makes USB unreachable, without opening the case.

At power-up, USB-C goes to the CH342F until the firmware switches it to the native USB. This script waits for the
CH342F's Serial-A port, opens it before ModemManager (TIOCEXCL), holds the ESP32 in reset through RTS (EN low),
releases it with GPIO0 low (download mode), then flashes the WiCAN build in the same process. Without a rescue window
in the firmware (USB_RESCUE_WINDOW_MS, main/board.c), it is a race against its boot: power it up again if the race is
lost.

Usage, WiCAN unplugged from the OBD port, USB-C plugged into the laptop:
    ~/.espressif/python_env/idf6.0_py3.12_env/bin/python tools/wican_secours.py
then plug the WiCAN into the OBD port. --sans-flash stops in download mode (port left to the CH342F).
"""

import argparse
import contextlib
import fcntl
import glob
import os
import sys
import termios
import time
from pathlib import Path

import esptool
import serial
from esptool.cmds import detect_chip

CH342_VID = "1a86"
BUILD = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "voiture-ecu" / "firmware-build-wican"


def serial_a() -> str | None:
    """Serial-A port (interface 0) of the CH342F, or None."""
    for tty in glob.glob("/sys/class/tty/ttyACM*"):
        try:
            interface = Path(os.path.realpath(tty + "/device"))
            if interface.name.endswith(":1.0") and (interface.parent / "idVendor").read_text().strip() == CH342_VID:
                return "/dev/" + Path(tty).name
        except OSError:
            continue
    return None


def grab(deadline: float) -> serial.Serial | None:
    """Opens Serial-A as soon as it appears, ESP32 held in reset. None on timeout."""
    while time.monotonic() < deadline:
        path = serial_a()
        if path is None:
            time.sleep(0.001)
            continue
        port = serial.Serial()
        port.port = path
        port.baudrate = 115200
        port.dtr = False  # GPIO0 released
        port.rts = True  # EN low from the open: the ESP32 stays in reset
        try:
            port.open()
            fcntl.ioctl(port.fileno(), termios.TIOCEXCL)  # ModemManager will not open it any more
        except (serial.SerialException, OSError):
            time.sleep(0.002)  # node not accessible yet (udev) or already taken
            continue
        return port
    return None


def download_mode(port: serial.Serial) -> None:
    """esptool "classic reset" sequence, starting from EN already low."""
    time.sleep(0.1)
    port.dtr = True  # GPIO0 low…
    port.rts = False  # …EN released (10 ms RC): the ROM reads GPIO0 low
    time.sleep(0.05)
    port.dtr = False


def flash_args(build: Path) -> list[str]:
    """ESP-IDF flash_args, paths made absolute."""
    out, after_address = [], False
    for token in (build / "flash_args").read_text().split():
        out.append(str(build / token) if after_address else token)
        after_address = token.startswith("0x") and not after_address
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--attendre", type=float, default=300, help="secondes d'attente au total (défaut 300)")
    parser.add_argument("--sans-flash", action="store_true", help="s'arrêter en mode téléchargement")
    parser.add_argument("--build", type=Path, default=BUILD)
    args = parser.parse_args()
    if not args.sans_flash and not (args.build / "flash_args").exists():
        print(f"Pas de build WiCAN dans {args.build} : BOARD=wican ./idf.sh build", file=sys.stderr)
        return 2

    deadline = time.monotonic() + args.attendre
    print("En attente du CH342F : brancher le WiCAN sur la prise OBD.", flush=True)
    attempt = 0
    while time.monotonic() < deadline:
        port = grab(deadline)
        if port is None:
            break
        attempt += 1
        try:
            download_mode(port)
            esp = detect_chip(port, connect_mode="no-reset")
        except Exception as e:  # port lost: the firmware switched USB before us
            print(f"Tentative {attempt} perdue ({type(e).__name__}) : débrancher le WiCAN, rebrancher.", flush=True)
            with contextlib.suppress(Exception):
                port.close()
            while serial_a() is not None and time.monotonic() < deadline:
                time.sleep(0.05)
            continue
        print(f"Tentative {attempt} : ESP32 en mode téléchargement sur {port.port}.", flush=True)
        if args.sans_flash:
            port.close()
            return 0
        options = ["--chip", "esp32s3", "-b", "921600", "--before", "no-reset", "--after", "hard-reset", "write-flash"]
        esptool.main([*options, *flash_args(args.build)], esp=esp)
        return 0
    print("Échéance atteinte sans reprendre la main.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
