#!/usr/bin/env python3
"""Liste d'interrogation de secours du firmware, tirée de definitions.yaml par le même code que celle du NAS.

Le fichier de définitions reste la seule source : `poll_table.h` est généré, et un test du logger
(`test_firmware_tables.py`) échoue s'il n'est plus à jour. Régénérer : `.venv/bin/python tools/gen_tables.py`.
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DEFS = ROOT / "definitions.yaml"
OUT = HERE.parent / "components" / "tripcore" / "include" / "poll_table.h"


def render(defs_path: Path = DEFS) -> str:
    if str(ROOT / "src") not in sys.path:
        sys.path.insert(0, str(ROOT / "src"))
    from dcipher.core.definitions import load  # noqa: PLC0415 : chemin du logger posé juste avant
    from dcipher.core.pollplan import poll_plan, poll_plan_text  # noqa: PLC0415

    text = poll_plan_text(poll_plan(load(defs_path)))
    lines = [
        "/* Généré par tools/gen_tables.py depuis definitions.yaml : ne pas modifier à la main. */",
        "#pragma once",
        "",
        "/* Liste d'interrogation de secours, au format servi par le NAS (GET /api/poll?format=text) : la carte s'en sert",
        " * tant qu'elle n'en a reçu aucune. */",
        "#define TC_POLL_PLAN_DEFAULT \\",
    ]
    rows = text.splitlines()
    for i, row in enumerate(rows):
        lines.append(f'    "{row}\\n"' + (" \\" if i < len(rows) - 1 else ""))
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    OUT.write_text(render(), encoding="utf-8")
    print(f"écrit : {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
