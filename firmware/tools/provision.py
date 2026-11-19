#!/usr/bin/env python3
"""Board settings (Wi-Fi, NAS address, token, mode) written to its NVS partition.

Secrets stay outside Nextcloud: ~/.config/voiture-ecu/board.env (mode 600), for example
    WIFI_SSID=...
    WIFI_PASS=...
    WIFI_SSID_1=...             (extra networks, optional: _1 to _3, with their WIFI_PASS_n)
    WIFI_PASS_1=...
    INGEST_URL=http://192.168.1.161:30131
    INGEST_TOKEN=...            (the same as /mnt/apps/dCipher/config/ingest-token)
    HOTSPOT_SSID=...            (phone hotspot for live view, optional: the three settings go together)
    HOTSPOT_PASS=...
    TS_AUTHKEY=tskey-auth-...
    TS_URL=http://100.99.89.56:30131   (the NAS on the tailnet)
    POLL=0                      (0: listen-only; 1: polls the ECU with the engine running)
    BENCH=0                     (1: simulated trip on the bench, CAN never opened)

This is the bootstrap: the NAS never replaces it. Extra networks, hotspot, Tailscale and turning polling off can also
come from the NAS (`GET /api/config`, `docs/protocols.md`), without provisioning again; POLL=1 can only be set here.

Without --flash: builds the image and prints the command. With --flash: writes it (board on USB, WITHOUT a CAN bus).
"""

from __future__ import annotations

import argparse
import csv
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

ENV = Path.home() / ".config" / "voiture-ecu" / "board.env"
NVS_OFFSET = "0x9000"
NVS_SIZE = "0x6000"  # partitions.csv
IDF = Path(os.environ.get("IDF_PATH", Path.home() / "softs" / "esp-idf-v6.0.3"))
LIMITS = {"WIFI_SSID": 32, "WIFI_PASS": 64, "INGEST_URL": 95, "INGEST_TOKEN": 79}
EXTRA_NETWORKS = (1, 2, 3)
HOTSPOT_LIMITS = {"HOTSPOT_SSID": 32, "HOTSPOT_PASS": 64, "TS_AUTHKEY": 127, "TS_URL": 95}
HOTSPOT_NVS = {"HOTSPOT_SSID": "hs_ssid", "HOTSPOT_PASS": "hs_pass", "TS_AUTHKEY": "ts_key", "TS_URL": "ts_url"}


def read_env(path: Path) -> dict[str, str]:
    mode = path.stat().st_mode
    if mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise SystemExit(f"{path} lisible par d'autres : chmod 600 {path}")
    values = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


def check(values: dict[str, str]) -> None:
    for key, limit in LIMITS.items():
        if not values.get(key):
            raise SystemExit(f"{key} manquant dans {ENV}")
        if len(values[key]) > limit:
            raise SystemExit(f"{key} trop long ({limit} caractères au plus)")
    for n in EXTRA_NETWORKS:
        ssid, password = values.get(f"WIFI_SSID_{n}", ""), values.get(f"WIFI_PASS_{n}", "")
        if bool(ssid) != bool(password):
            raise SystemExit(f"WIFI_SSID_{n} et WIFI_PASS_{n} vont ensemble")
        if len(ssid) > LIMITS["WIFI_SSID"] or len(password) > LIMITS["WIFI_PASS"]:
            raise SystemExit(f"réseau {n} : nom ou mot de passe trop long")
    if len(values["INGEST_TOKEN"]) < 32:
        raise SystemExit("INGEST_TOKEN trop court : 32 caractères au moins")
    if not values["INGEST_URL"].startswith("http://"):
        raise SystemExit("INGEST_URL : http://<ip du NAS>:30131")
    given = [key for key in HOTSPOT_LIMITS if values.get(key)]
    if given and len(given) != len(HOTSPOT_LIMITS):
        raise SystemExit("HOTSPOT_SSID, HOTSPOT_PASS, TS_AUTHKEY et TS_URL vont ensemble")
    for key in given:
        if len(values[key]) > HOTSPOT_LIMITS[key]:
            raise SystemExit(f"{key} trop long ({HOTSPOT_LIMITS[key]} caractères au plus)")
    if given and not values["TS_URL"].startswith("http://"):
        raise SystemExit("TS_URL : http://<ip Tailscale du NAS>:30131")
    for key in ("POLL", "BENCH"):
        if values.get(key, "0") not in ("0", "1"):
            raise SystemExit(f"{key} vaut 0 ou 1")


def nvs_rows(values: dict[str, str]) -> list[tuple[str, str, str, str]]:
    rows = [
        ("key", "type", "encoding", "value"),
        ("voiture", "namespace", "", ""),
        ("ssid", "data", "string", values["WIFI_SSID"]),
        ("pass", "data", "string", values["WIFI_PASS"]),
        ("url", "data", "string", values["INGEST_URL"]),
        ("token", "data", "string", values["INGEST_TOKEN"]),
        ("poll", "data", "u8", values.get("POLL", "0")),
        ("bench", "data", "u8", values.get("BENCH", "0")),
    ]
    for n in EXTRA_NETWORKS:
        if values.get(f"WIFI_SSID_{n}"):
            rows.append((f"ssid{n}", "data", "string", values[f"WIFI_SSID_{n}"]))
            rows.append((f"pass{n}", "data", "string", values[f"WIFI_PASS_{n}"]))
    rows += [(nvs, "data", "string", values[key]) for key, nvs in HOTSPOT_NVS.items() if values.get(key)]
    return rows


def build_image(values: dict[str, str], out: Path) -> None:
    rows = nvs_rows(values)
    with tempfile.TemporaryDirectory() as tmp:
        table = Path(tmp) / "nvs.csv"
        with table.open("w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerows(rows)
        generator = IDF / "components" / "nvs_flash" / "nvs_partition_generator" / "nvs_partition_gen.py"
        subprocess.run(
            [
                sys.executable,
                str(generator),
                "generate",
                str(table),
                str(out),
                NVS_SIZE,
            ],
            check=True,
        )
    out.chmod(0o600)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env", type=Path, default=ENV)
    parser.add_argument("--port", default="/dev/ttyACM0")
    parser.add_argument("--flash", action="store_true", help="écrire la partition NVS sur la carte")
    args = parser.parse_args()
    values = read_env(args.env)
    check(values)
    out = args.env.with_name("board-nvs.bin")
    build_image(values, out)
    command = [
        "python",
        "-m",
        "esptool",
        "--chip",
        "esp32s3",
        "-p",
        args.port,
        "write-flash",
        NVS_OFFSET,
        str(out),
    ]
    mode = "interrogation" if values.get("POLL") == "1" else "écoute seule"
    print(f"image NVS : {out} ({mode}{', banc' if values.get('BENCH') == '1' else ''})")
    if not args.flash:
        print("à écrire, carte en USB et sans bus :", " ".join(command))
        return 0
    return subprocess.run(command, check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
