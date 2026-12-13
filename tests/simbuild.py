"""Where the simulated firmware (firmware/test/sim) of this copy of the repository is built: its Makefile names the
directory, one per copy."""

from __future__ import annotations

import subprocess
from pathlib import Path

SIM_DIR = Path(__file__).resolve().parents[1] / "firmware" / "test" / "sim"


def build_dir(sim: Path = SIM_DIR, cwd: Path | None = None) -> Path:
    """The `build-dir` of the Makefile in `sim`, run from `cwd` (by default `sim` itself)."""
    args = ["make", "-s", "-f", str(sim / "Makefile"), "build-dir"]
    out = subprocess.run(args, cwd=cwd or sim, check=True, capture_output=True, text=True)
    return Path(out.stdout.strip())


SIM_BUILD = build_dir()
