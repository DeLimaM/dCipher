"""Share of firmware/main run by the simulated firmware (firmware/test/sim), every file of main/ counted.

Files built for the simulation: lines executed and executable lines as gcov counts them. Files not built: their
statement lines, counted from the source (slightly more than gcov would count), none of them run.

Usage: sim_coverage.py BUILD_MAIN MAIN_DIR: prints one line per file and the total. The floor lives in
tests/firmware/test_sim_trip.py.
"""

from __future__ import annotations

import itertools
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

GCOV_FILE = re.compile(r"^File '(?P<path>.+)'$")
GCOV_LINES = re.compile(r"^Lines executed:(?P<pct>[\d.]+)% of (?P<total>\d+)$")
COMMENT = re.compile(r"/\*.*?\*/", re.S)
NOT_A_STATEMENT = {"{", "}", "};", "} else {", "else {", "else"}


@dataclass(frozen=True)
class FileCoverage:
    """Lines of one file of main/: run, executable, and whether the simulation builds it."""

    name: str
    run: int
    lines: int
    built: bool


def statement_lines(source: str) -> int:
    """Lines holding code: neither blank, comment, preprocessor nor a lone brace."""
    text = COMMENT.sub(lambda m: "\n" * m.group(0).count("\n"), source)
    count = 0
    for line in text.splitlines():
        stripped = line.split("//", 1)[0].strip()
        if stripped and not stripped.startswith("#") and stripped not in NOT_A_STATEMENT:
            count += 1
    return count


def gcov_lines(build_main: Path) -> dict[str, tuple[int, int]]:
    """{file name: (lines run, executable lines)} for the sources of main/ that gcov has data for."""
    data = sorted(str(p) for p in build_main.glob("*.gcno"))
    if not data:
        return {}
    out = subprocess.run(
        ["gcov", "-n", *data], cwd=build_main, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    result: dict[str, tuple[int, int]] = {}
    for line, nxt in itertools.pairwise(out):
        file = GCOV_FILE.match(line)
        lines = GCOV_LINES.match(nxt)
        if file and lines and "/main/" in file["path"]:
            total = int(lines["total"])
            result[Path(file["path"]).name] = (round(float(lines["pct"]) * total / 100), total)
    return result


def report(build_main: Path, main_dir: Path) -> list[FileCoverage]:
    """Every .c of main/, built or not."""
    measured = gcov_lines(build_main)
    rows = []
    for source in sorted(main_dir.glob("*.c")):
        if source.name in measured:
            run, total = measured[source.name]
            rows.append(FileCoverage(source.name, run, total, True))
        else:
            rows.append(FileCoverage(source.name, 0, statement_lines(source.read_text(encoding="utf-8")), False))
    return rows


def share(rows: list[FileCoverage]) -> float:
    """Percentage of the lines of main/ run."""
    total = sum(r.lines for r in rows)
    return 100 * sum(r.run for r in rows) / total if total else 0.0


def main(argv: list[str]) -> int:
    build_main, main_dir = Path(argv[1]), Path(argv[2])
    rows = report(build_main, main_dir)
    for r in rows:
        state = "built" if r.built else "not built"
        print(f"{r.name:18} {r.run:5} / {r.lines:5}  {100 * r.run / r.lines if r.lines else 0:5.1f} %  {state}")
    print(f"{'firmware/main':18} {sum(r.run for r in rows):5} / {sum(r.lines for r in rows):5}  {share(rows):5.1f} %")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
