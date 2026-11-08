#!/usr/bin/env python3
"""Tables du firmware tirées de logger/definitions.yaml : requêtes à envoyer, trames diffusées à garder.

Le fichier de définitions reste la seule source : `poll_table.h` est généré, et un test du logger
(`test_firmware_tables.py`) échoue s'il n'est plus à jour. Régénérer : `logger/.venv/bin/python tools/gen_tables.py`.
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DEFS = ROOT / "logger" / "definitions.yaml"
OUT = HERE.parent / "components" / "tripcore" / "include" / "poll_table.h"


def render(defs_path: Path = DEFS) -> str:
    if str(ROOT / "logger" / "src") not in sys.path:
        sys.path.insert(0, str(ROOT / "logger" / "src"))
    from ecu_logger.definitions import UDS_READ_DID, load  # noqa: PLC0415 : chemin du logger posé juste avant

    defs = load(defs_path)
    lines = [
        "/* Généré par tools/gen_tables.py depuis logger/definitions.yaml : ne pas modifier à la main. */",
        "#pragma once",
        "",
        '#include "tripcore.h"',
        "",
        f'#define TC_DEFS_VERSION "{defs.version}"',
        "",
        "/* Requêtes de lecture (service, identifiant, période en ms), dans l'ordre du fichier. */",
        "static const tc_poll_entry_t TC_POLL_TABLE[] = {",
    ]
    for s in defs.signals:
        service = 0x22 if s.service == UDS_READ_DID else 0x01
        width = 4 if service == 0x22 else 2
        lines.append(f"    {{0x{service:02X}, 0x{s.ident:0{width}X}, {round(s.period * 1000)}}}, /* {s.name} */")
    lines += [
        "};",
        "",
        "/* Trames diffusées gardées (identifiant, intervalle minimal en ms). */",
        "static const tc_keep_t TC_KEEP_TABLE[] = {",
    ]
    kept: dict[int, int] = {}
    names: dict[int, list[str]] = {}
    for b in defs.broadcast:
        period = round(b.min_period * 1000)
        kept[b.can_id] = min(kept.get(b.can_id, period), period)  # la plus fine des valeurs lues dans la trame
        names.setdefault(b.can_id, []).append(b.name)
    for can_id in sorted(kept):
        lines.append(f"    {{0x{can_id:03X}, {kept[can_id]}}}, /* {', '.join(names[can_id])} */")
    lines += ["};", ""]
    return "\n".join(lines)


def main() -> int:
    OUT.write_text(render(), encoding="utf-8")
    print(f"écrit : {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
