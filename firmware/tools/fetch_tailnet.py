#!/usr/bin/env python3
"""Télécharge les composants Tailscale du firmware (versions figées, empreintes vérifiées), hors de Nextcloud.

idf.sh désactive le gestionnaire de composants (pas de managed_components/ synchronisé) : ces composants sont posés
dans ~/.cache/voiture-ecu/third_party/, où firmware/CMakeLists.txt les trouve. Sans eux, le firmware se construit
sans le direct par le partage de connexion.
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
# (dossier attendu par les REQUIRES de MicroLink, URL, SHA-256)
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


# MicroLink n'ouvre qu'un relais DERP et y envoie tout, y compris vers un pair rattaché à un autre : le sien doit être
# celui du NAS. Région codée en dur dans le composant (9, Dallas), 18 = Paris, celle du NAS.
#
# wireguard_lwip met netif->state à NULL le temps de signaler le lien levé ou tombé, et le fait à chaque paquet de
# données reçu. Par le relais DERP, la tâche de MicroLink traite ces paquets pendant que le fil tcpip envoie (lwIP sans
# verrou du cœur) : l'envoi lit alors un état NULL et la carte plante (LoadProhibited dans
# peer_lookup_by_allowed_ip). Correctifs : le lien n'est signalé qu'à un vrai changement, et les deux fonctions
# d'envoi lisent l'état une seule fois et refusent le paquet s'il est NULL (TCP le réémet).
_LINK = r"device->netif->state = NULL; netif_set_link_{0}\(device->netif\); device->netif->state = device;"
_STATE = r"\tstruct wireguard_device \*device = \(struct wireguard_device \*\)netif->state;\n"
_STATE_READ = (
    "\tstruct wireguard_device *device = (struct wireguard_device *)*(void *volatile *)&netif->state;\n"
    "\tif (device == NULL) {\n\t\treturn ERR_IF;\n\t}\n"
)
# (fichier, motif, remplacement, nombre d'occurrences attendu)
PATCHES = {
    "microlink": (("include/microlink_internal.h", r"^(#define ML_DERP_REGION\s+)9\b", r"\g<1>18", 1),),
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
        raise SystemExit(f"{name} : empreinte inattendue {digest}")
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
            raise SystemExit(f"{name} : correctif non applicable à {relative} ({count} au lieu de {expected})")
        path.write_text(text, encoding="utf-8")


def main() -> int:
    for name, url, expected in COMPONENTS:
        install(name, fetch(url), expected, TARGET)
        print(f"{name} : {TARGET / name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
