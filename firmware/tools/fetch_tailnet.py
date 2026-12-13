#!/usr/bin/env python3
"""Downloads the firmware's Tailscale components (pinned versions, verified hashes), outside Nextcloud.

idf.sh disables the component manager (no synchronised managed_components/): these components are placed in
~/.cache/voiture-ecu/third_party/, where firmware/CMakeLists.txt finds them. The firmware does not build without
them: Tailscale is the board's only way to the NAS.
"""

from __future__ import annotations

import hashlib
import io
import re
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

TARGET = Path.home() / ".cache" / "voiture-ecu" / "third_party"
BASE = "https://components-file.espressif.com/components"
# (folder expected by MicroLink's REQUIRES, URL, SHA-256)
COMPONENTS = (
    (
        "microlink",
        f"{BASE}/fugo101/microlink/3.2.0/fugo101__microlink-v3.2.0.zip",
        "3d8a53c7547ba9e2658f939c4ee0d03ce338d8f8bf49c4ff16f026bd5c30eb35",
    ),
    (
        "wireguard_lwip",
        f"{BASE}/fugo101/wireguard_lwip/1.0.3/fugo101__wireguard_lwip-v1.0.3.zip",
        "0ad84b491ac8384177dd20a3ccc3aaee494b135a770edb6afac80ce2ef8d9972",
    ),
    (
        "espressif__cjson",
        f"{BASE}/espressif/cjson/1.7.19~2/espressif__cjson-v1.7.19_2.zip",
        "2e13f18fa612d85eeec4001dee87b246beac64cf019bc28d4c4e2e1910adc7f1",
    ),
)


# MicroLink opens only one DERP relay and sends everything there, including to a peer attached to another one: its
# relay must be the NAS one, which can change. The region hard-coded in the component (9, Dallas) becomes a variable,
# `ml_derp_region` (18, Paris, by default), set by main/board_tunnel.c before microlink_init: announced to the control
# server and used for the connection, even when the server still holds the previous one. The peer's region is exposed
# in microlink_peer_info_t, so that the board can follow the NAS.
#
# wireguard_lwip sets netif->state to NULL while it reports the link up or down, and does so on every data packet
# received. Through the DERP relay, the MicroLink task handles these packets while the tcpip thread sends (lwIP
# without core locking): the send then reads a NULL state and the board crashes (LoadProhibited in
# peer_lookup_by_allowed_ip). Fixes: the link is reported only on a real change, and both send functions read the
# state only once and refuse the packet if it is NULL (TCP retransmits it).
_LINK = r"device->netif->state = NULL; netif_set_link_{0}\(device->netif\); device->netif->state = device;"
_STATE = r"\tstruct wireguard_device \*device = \(struct wireguard_device \*\)netif->state;\n"
_STATE_READ = (
    "\tstruct wireguard_device *device = (struct wireguard_device *)*(void *volatile *)&netif->state;\n"
    "\tif (device == NULL) {\n\t\treturn ERR_IF;\n\t}\n"
)
# (file, pattern, replacement, expected number of occurrences)
PATCHES = {
    "microlink": (
        (
            "include/microlink_internal.h",
            r"^(#define ML_DERP_REGION\s+)9\b.*$",
            r"\g<1>ml_derp_region /* microlink.h */",
            1,
        ),
        (
            "include/microlink.h",
            r"(\n    bool direct_path;[^\n]*\n)(\} microlink_peer_info_t;\n)",
            "\\g<1>    uint16_t derp_region;       /* home DERP region of the peer, 0 if unknown */\n\\g<2>"
            "\n/* DERP region announced and joined (Tailscale region id), read when the stack starts. */\n"
            "extern uint16_t ml_derp_region;\n",
            1,
        ),
        (
            "src/microlink.c",
            r"^(esp_err_t microlink_get_peer_info\(const microlink_t \*ml, int index, "
            r"microlink_peer_info_t \*info\) \{)",
            "uint16_t ml_derp_region = 18; /* Paris */\n\n\\g<1>",
            1,
        ),
        (
            "src/microlink.c",
            r"(\n    info->direct_path = p->has_direct_path;\n)",
            "\\g<1>    info->derp_region = p->derp_region;\n",
            1,
        ),
        (
            "src/ml_coord.c",
            r"if \(ml->derp_home_region == 0\) \{",
            "if (ml->derp_home_region != ML_DERP_REGION) {",
            2,
        ),
    ),
    "wireguard_lwip": (
        (
            "src/wireguardif.c",
            _LINK.format("up"),
            "if (!netif_is_link_up(device->netif)) { "
            "device->netif->state = NULL; netif_set_link_up(device->netif); device->netif->state = device; }",
            2,
        ),
        (
            "src/wireguardif.c",
            _LINK.format("down"),
            "if (netif_is_link_up(device->netif)) { "
            "device->netif->state = NULL; netif_set_link_down(device->netif); device->netif->state = device; }",
            2,
        ),
        (
            "src/wireguardif.c",
            r"(static err_t wireguardif_peer_output\(struct netif \*netif, struct pbuf \*q, "
            r"struct wireguard_peer \*peer\) \{\n)" + _STATE,
            "\\g<1>" + _STATE_READ,
            1,
        ),
        (
            "src/wireguardif.c",
            r"(static err_t wireguardif_output\(struct netif \*netif, struct pbuf \*q, "
            r"const ip4_addr_t \*ipaddr\) \{\n)" + _STATE,
            "\\g<1>" + _STATE_READ,
            1,
        ),
    ),
}


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


def install(name: str, archive: bytes, expected: str, target: Path) -> None:
    digest = hashlib.sha256(archive).hexdigest()
    if digest != expected:
        raise SystemExit(f"{name}: unexpected hash {digest}")
    folder = target / name
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    with zipfile.ZipFile(io.BytesIO(archive)) as zf:
        zf.extractall(folder)
    apply_patches(name, folder)


def apply_patches(name: str, folder: Path) -> None:
    for relative, pattern, replacement, expected in PATCHES.get(name, ()):
        path = folder / relative
        text, count = re.subn(pattern, replacement, path.read_text(encoding="utf-8"), flags=re.MULTILINE)
        if count != expected:
            raise SystemExit(f"{name}: patch does not apply to {relative} ({count} instead of {expected})")
        path.write_text(text, encoding="utf-8")


def main() -> int:
    for name, url, expected in COMPONENTS:
        install(name, fetch(url), expected, TARGET)
        print(f"{name}: {TARGET / name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
