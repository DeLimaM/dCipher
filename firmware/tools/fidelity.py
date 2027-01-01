#!/usr/bin/env python3
"""Compares the states that the simulated board goes through in the tests with those of the real one in the car.

    fidelity.py learn CAR.json DATA...    the steps found in a copy of the NAS's `status/` and `archive/`
    fidelity.py hold CAR.json FOLDER      the steps that the tests left there: fails with one that none of them made

A step is a change of state that the board reports: how a wake-up began and ended, a phase after another, an
event of a recording after another of the same kind. The tests prove nothing about a step that they never make.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from dcipher.domain.recording import TripEvent
from dcipher.infrastructure.tripformat import TripFormatError, TripReader

SEQUENCES = ("stop_start", "screen")  # events whose content is a state: what counts is the one it follows


def read_lines(path: Path) -> Iterator[dict[str, Any]]:
    for line in path.read_text().splitlines() if path.exists() else []:
        try:
            yield json.loads(line)
        except ValueError:  # the line being written when the file was copied
            continue


def status_steps(folder: Path) -> Iterator[str]:
    for wake in read_lines(folder / "wakes.jsonl"):
        captures = "captures" if wake["captures"] else "nothing"
        yield f"wake: {wake['reset']}, {wake['woke']}, network {wake['net']}, {captures}, {wake['slept']}"
    before: dict[str, Any] = {}
    for status in read_lines(folder / "heap.jsonl"):
        if phase := status.get("phase"):
            was = before["phase"] if before.get("boot") == status["boot"] else "start"
            if was != phase:
                yield f"phase: {was} > {phase}"
            before = status


def event_steps(events: Iterable[TripEvent]) -> Iterator[str]:
    states: dict[str, str] = {}
    for event in events:
        if event.kind in SEQUENCES:
            yield f"{event.kind}: {states.get(event.kind, 'start')} > {event.detail}"
            states[event.kind] = event.detail
        else:
            yield f"event: {event.kind}"


def steps(data: Path) -> set[str]:
    """Those of a folder of the NAS: `status/` and `archive/`."""
    found = set(status_steps(data / "status"))
    for path in data.glob("archive/**/*.bin"):
        with contextlib.suppress(TripFormatError):
            found.update(event_steps(record for record in TripReader(path) if isinstance(record, TripEvent)))
    return found


def learn(car_file: Path, folders: list[Path]) -> int:
    car = json.loads(car_file.read_text()) if car_file.exists() else {"steps": [], "explained": {}}
    learnt = set[str]().union(*map(steps, folders))
    print(*sorted(learnt - set(car["steps"])), sep="\n")
    car["steps"] = sorted(learnt | set(car["steps"]))
    car_file.write_text(json.dumps(car, indent=2) + "\n")
    return 0


def hold(car_file: Path, folder: Path) -> int:
    car = json.loads(car_file.read_text())
    runs = sorted(folder.glob("*.json"))
    made = set[str]().union(*(json.loads(path.read_text()) for path in runs))
    never = [step for step in car["steps"] if step not in made and step not in car["explained"]]
    print(f"{len(car['steps'])} steps of the car, {len(never)} that the simulated board never made in {len(runs)} runs")
    print(*never, sep="\n")
    return int(bool(never) or not runs)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("what", choices=["learn", "hold"])
    parser.add_argument("car", type=Path)
    parser.add_argument("folders", type=Path, nargs="+")
    arguments = parser.parse_args()
    if arguments.what == "learn":
        return learn(arguments.car, arguments.folders)
    return hold(arguments.car, arguments.folders[0])


if __name__ == "__main__":
    sys.exit(main())
