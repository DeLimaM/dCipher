#!/usr/bin/env python3
"""Board settings (Wi-Fi, Tailscale and the NAS on the tailnet, token, mode) written to its NVS partition.

Secrets are read from the NAS at each run, /mnt/apps/dCipher/keys/board.env, and never kept on the laptop:
    WIFI_SSID=...
    WIFI_PASS=...
    WIFI_SSID_1=...             (extra networks, optional: _1 to _3, with their WIFI_PASS_n)
    WIFI_PASS_1=...
    INGEST_TOKEN=...            (the same as /mnt/apps/dCipher/config/ingest-token)
    TS_AUTHKEY=tskey-auth-...   (the board reaches the NAS through Tailscale only)
    TS_URL=http://100.99.89.56:30131   (the NAS on the tailnet)
    HOTSPOT_SSID=...            (phone hotspot: with Tailscale, as the NAS settings have them)
    HOTSPOT_PASS=...
    POLL=0                      (0: listen-only; 1: polls the ECU with the engine running)

This is the bootstrap: the NAS never replaces it. Extra networks, hotspot, Tailscale and turning polling off can also
come from the NAS (`GET /api/config`, `docs/protocols.md`), without provisioning again; POLL=1 can only be set here.

Without --flash: only checks the settings. With --flash: writes them (board on USB, WITHOUT a CAN bus), through the
board's bridge, asked of the MediaNav key if needed (usb_bridge.py), unless --port names it. --env reads a local file
(mode 600) instead of the NAS's.

Environment: DCIPHER_SSH (ssh host, default nas), DCIPHER_NAS_ROOT (default /mnt/apps/dCipher).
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

SSH_HOST = os.environ.get("DCIPHER_SSH", "nas")
NAS_ENV = os.environ.get("DCIPHER_NAS_ROOT", "/mnt/apps/dCipher") + "/keys/board.env"
NVS_OFFSET = "0x9000"
NVS_SIZE = "0x6000"  # partitions.csv
BRIDGE_TOOL = Path(__file__).resolve().with_name("usb_bridge.py")
IDF = Path(os.environ.get("IDF_PATH", Path.home() / "softs" / "esp-idf-v6.0.3"))
LIMITS = {
    "WIFI_SSID": 32,
    "WIFI_PASS": 64,
    "INGEST_TOKEN": 79,
    "HOTSPOT_SSID": 32,
    "HOTSPOT_PASS": 64,
    "TS_AUTHKEY": 127,
    "TS_URL": 95,
}
EXTRA_NETWORKS = (1, 2, 3)
TUNNEL_NVS = {"HOTSPOT_SSID": "hs_ssid", "HOTSPOT_PASS": "hs_pass", "TS_AUTHKEY": "ts_key", "TS_URL": "ts_url"}


def parse_env(text: str) -> dict[str, str]:
    """KEY=value lines; comments and other lines skipped."""
    values = {}
    for raw in text.splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


def read_env(path: Path) -> dict[str, str]:
    """Settings of a local file, refused when others can read it."""
    if path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise SystemExit(f"{path} readable by others: chmod 600 {path}")
    return parse_env(path.read_text(encoding="utf-8"))


def fetch_env() -> dict[str, str]:
    """Settings kept on the NAS."""
    command = ["ssh", "-o", "BatchMode=yes", SSH_HOST, "cat", NAS_ENV]
    result = subprocess.run(command, stdout=subprocess.PIPE, text=True, check=False)
    if result.returncode != 0:
        raise SystemExit(f"{NAS_ENV} not read on {SSH_HOST}")
    return parse_env(result.stdout)


def check(values: dict[str, str]) -> None:
    for key, limit in LIMITS.items():
        if not values.get(key):
            raise SystemExit(f"{key} missing from the board settings")
        if len(values[key]) > limit:
            raise SystemExit(f"{key} too long ({limit} characters at most)")
    for n in EXTRA_NETWORKS:
        ssid, password = values.get(f"WIFI_SSID_{n}", ""), values.get(f"WIFI_PASS_{n}", "")
        if bool(ssid) != bool(password):
            raise SystemExit(f"WIFI_SSID_{n} and WIFI_PASS_{n} go together")
        if len(ssid) > LIMITS["WIFI_SSID"] or len(password) > LIMITS["WIFI_PASS"]:
            raise SystemExit(f"network {n}: name or password too long")
    if len(values["INGEST_TOKEN"]) < 32:
        raise SystemExit("INGEST_TOKEN too short: 32 characters at least")
    if not values["TS_URL"].startswith("http://"):
        raise SystemExit("TS_URL: http://<NAS Tailscale address>:30131")
    if values.get("POLL", "0") not in ("0", "1"):
        raise SystemExit("POLL is 0 or 1")


def nvs_rows(values: dict[str, str]) -> list[tuple[str, str, str, str]]:
    rows = [
        ("key", "type", "encoding", "value"),
        ("voiture", "namespace", "", ""),
        ("ssid", "data", "string", values["WIFI_SSID"]),
        ("pass", "data", "string", values["WIFI_PASS"]),
        ("token", "data", "string", values["INGEST_TOKEN"]),
        ("poll", "data", "u8", values.get("POLL", "0")),
    ]
    for n in EXTRA_NETWORKS:
        if values.get(f"WIFI_SSID_{n}"):
            rows.append((f"ssid{n}", "data", "string", values[f"WIFI_SSID_{n}"]))
            rows.append((f"pass{n}", "data", "string", values[f"WIFI_PASS_{n}"]))
    rows += [(nvs, "data", "string", values[key]) for key, nvs in TUNNEL_NVS.items()]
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


def bridge_port() -> str | None:
    """The bridge's port from usb_bridge.py (it prints why on stderr when there is none)."""
    result = subprocess.run([sys.executable, "-I", str(BRIDGE_TOOL)], stdout=subprocess.PIPE, text=True, check=False)
    return result.stdout.strip() if result.returncode == 0 else None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env", type=Path, help="local settings file (default: the NAS's)")
    parser.add_argument("--port", help="the bridge's serial port (default: asked of the board)")
    parser.add_argument("--flash", action="store_true", help="write the NVS partition to the board")
    args = parser.parse_args()
    values = read_env(args.env) if args.env else fetch_env()
    check(values)
    print("settings valid:", "polling" if values.get("POLL") == "1" else "listen-only")
    if not args.flash:
        return 0
    port = args.port or bridge_port()
    if port is None:
        return 1
    with tempfile.TemporaryDirectory() as tmp:
        image = Path(tmp) / "board-nvs.bin"
        build_image(values, image)
        return subprocess.run(esptool_command(port, image), check=False).returncode


def esptool_command(port: str, image: Path) -> list[str]:
    """Writes the NVS image to the board behind `port`."""
    return [sys.executable, "-m", "esptool", "--chip", "esp32s3", "-p", port, "write-flash", NVS_OFFSET, str(image)]


if __name__ == "__main__":
    sys.exit(main())
