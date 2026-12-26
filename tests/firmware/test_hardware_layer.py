"""The board's code reaches the hardware through board.h only (firmware/main).

The hardware layer is board.h and the board*.c files that implement it, with board_pins.h private to them. Every other
file of firmware/main includes, besides the C library and the project's own headers, only the kernel (FreeRTOS),
the memory placement attributes (esp_attr.h) and the software cryptography (psa/crypto.h).
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAIN = ROOT / "firmware" / "main"
# Headers of the project: firmware/main, the plain C components, the MediaNav key.
PROJECT_DIRS = [
    MAIN,
    *sorted((ROOT / "firmware" / "components").glob("*/include")),
    ROOT / "firmware" / "components" / "key",
    ROOT / "firmware" / "components" / "key" / "core",
]
PLATFORM_ALLOWED = {"esp_attr.h", "psa/crypto.h"}
INCLUDE = re.compile(r'^\s*#\s*include\s+"([^"]+)"', re.M)


def is_hardware_layer(path: Path) -> bool:
    return path.name.startswith("board")


def quoted_includes(source: str) -> list[str]:
    return INCLUDE.findall(source)


def forbidden_includes(source: str, project_headers: set[str]) -> list[str]:
    """Quoted includes a file outside the hardware layer may not use."""
    return [
        h
        for h in quoted_includes(source)
        if h not in project_headers and h not in PLATFORM_ALLOWED and not h.startswith("freertos/")
    ]


def project_headers() -> set[str]:
    return {p.name for d in PROJECT_DIRS for p in d.glob("*.h")}


def test_the_rule_flags_a_driver_include():
    headers = {"board.h", "tripnet.h"}
    source = '#include "board.h"\n#include "esp_wifi.h"\n  # include "freertos/task.h"\n#include "esp_attr.h"\n'
    assert forbidden_includes(source, headers) == ["esp_wifi.h"]
    assert forbidden_includes('#include "tripnet.h"\n#include <stdio.h>\n', headers) == []


def test_only_the_hardware_layer_includes_esp_idf():
    headers = project_headers()
    found = {
        p.name: bad
        for p in sorted(MAIN.glob("*.[ch]"))
        if not is_hardware_layer(p) and (bad := forbidden_includes(p.read_text(encoding="utf-8"), headers))
    }
    assert found == {}


def test_board_h_exposes_no_driver():
    """The interface itself: the kernel's types, the project's, nothing of ESP-IDF's drivers."""
    assert forbidden_includes((MAIN / "board.h").read_text(encoding="utf-8"), project_headers()) == []


def test_pins_stay_inside_the_hardware_layer():
    users = {p.name for p in MAIN.glob("*.[ch]") if "board_pins.h" in quoted_includes(p.read_text(encoding="utf-8"))}
    assert users and all(is_hardware_layer(MAIN / name) for name in users)
