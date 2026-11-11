#!/usr/bin/env python3
"""Reprendre la main sur un WiCAN Pro dont le firmware rend l'USB injoignable, sans ouvrir le boîtier.

À la mise sous tension, l'USB-C va au CH342F tant que le firmware ne l'a pas basculé vers l'USB natif. Ce script attend
le port Serial-A du CH342F, l'ouvre avant ModemManager (TIOCEXCL), tient l'ESP32 en reset par RTS (EN bas), le relâche
avec GPIO0 bas (mode téléchargement), puis flashe le build WiCAN dans le même processus. Sans fenêtre de secours dans le
firmware (USB_RESCUE_WINDOW_MS, main/board.c), c'est une course contre son démarrage : recommencer la mise sous
tension si elle est perdue.

Usage, WiCAN débranché de la prise OBD, USB-C branché au laptop :
    ~/.espressif/python_env/idf6.0_py3.12_env/bin/python tools/wican_secours.py
puis brancher le WiCAN sur la prise OBD. --sans-flash s'arrête en mode téléchargement (port laissé au CH342F).
"""

import argparse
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
    """Port Serial-A (interface 0) du CH342F, ou None."""
    for tty in glob.glob("/sys/class/tty/ttyACM*"):
        try:
            interface = Path(os.path.realpath(tty + "/device"))
            if interface.name.endswith(":1.0") and (interface.parent / "idVendor").read_text().strip() == CH342_VID:
                return "/dev/" + Path(tty).name
        except OSError:
            continue
    return None


def grab(deadline: float) -> serial.Serial | None:
    """Ouvre Serial-A dès son apparition, ESP32 tenu en reset. None à l'échéance."""
    while time.monotonic() < deadline:
        path = serial_a()
        if path is None:
            time.sleep(0.001)
            continue
        port = serial.Serial()
        port.port = path
        port.baudrate = 115200
        port.dtr = False  # GPIO0 libre
        port.rts = True  # EN bas dès l'ouverture : l'ESP32 reste en reset
        try:
            port.open()
            fcntl.ioctl(port.fileno(), termios.TIOCEXCL)  # ModemManager ne l'ouvrira plus
        except (serial.SerialException, OSError):
            time.sleep(0.002)  # nœud pas encore accessible (udev) ou déjà pris
            continue
        return port
    return None


def download_mode(port: serial.Serial) -> None:
    """Séquence « classic reset » d'esptool, à partir d'EN déjà bas."""
    time.sleep(0.1)
    port.dtr = True  # GPIO0 bas…
    port.rts = False  # …EN relâché (RC de 10 ms) : la ROM lit GPIO0 bas
    time.sleep(0.05)
    port.dtr = False


def flash_args(build: Path) -> list[str]:
    """flash_args d'ESP-IDF, chemins rendus absolus."""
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
        except Exception as e:  # port perdu : le firmware a basculé l'USB avant nous
            print(f"Tentative {attempt} perdue ({type(e).__name__}) : débrancher le WiCAN, rebrancher.", flush=True)
            try:
                port.close()
            except Exception:
                pass
            while serial_a() is not None and time.monotonic() < deadline:
                time.sleep(0.05)
            continue
        print(f"Tentative {attempt} : ESP32 en mode téléchargement sur {port.port}.", flush=True)
        if args.sans_flash:
            port.close()
            return 0
        esptool.main(
            ["--chip", "esp32s3", "-b", "921600", "--before", "no-reset", "--after", "hard-reset", "write-flash"]
            + flash_args(args.build),
            esp=esp,
        )
        return 0
    print("Échéance atteinte sans reprendre la main.", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
