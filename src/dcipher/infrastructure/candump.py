"""Frames as text, in the format of `candump -l`, which `canplayer` reads back."""

import re
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import TextIO

from ..domain.recording import TripEvent, TripFrame

FRAME = re.compile(r"^\((\d+\.\d+)\)\s+\S+\s+([0-9A-Fa-f]{3})#((?:[0-9A-Fa-f]{2}){0,8})\s*$")
# A line that starts with `#` is a comment for `canplayer`: what happened besides the frames goes there.
EVENT = re.compile(r"^# \((\d+\.\d+)\) (\S+) ?(.*)$")


def frame_line(ts: float, iface: str, can_id: int, data: bytes, *, extended: bool = False, remote: bool = False) -> str:
    """The line of one frame, line break included."""
    ident = f"{can_id:08X}" if extended else f"{can_id:03X}"
    return f"({ts:.6f}) {iface} {ident}#{'R' if remote else data.hex().upper()}\n"


def event_line(ts: float, kind: str, detail: str) -> str:
    """The line of one event, line break included."""
    return f"# ({ts:.6f}) {kind} {' '.join(detail.splitlines())}\n"


class LogReader:
    """The frames of 11 bits and the events of a log, each with its time; the other lines are skipped."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def start(self) -> float:
        """Time of the first frame, 0 without any."""
        return next((ts for ts, record in self if isinstance(record, TripFrame)), 0.0)

    def __iter__(self) -> Iterator[tuple[float, TripFrame | TripEvent]]:
        with self._path.open(encoding="ascii", errors="replace") as file:
            for line in file:
                if found := FRAME.match(line):
                    ts = float(found[1])
                    yield ts, TripFrame(0, int(found[2], 16), bytes.fromhex(found[3]))
                elif found := EVENT.match(line):
                    yield float(found[1]), TripEvent(0, found[2], found[3])


def write_log(out: TextIO, records: Iterable[tuple[float, TripFrame | TripEvent]], iface: str) -> None:
    """Writes records with their time."""
    for ts, record in records:
        if isinstance(record, TripFrame):
            out.write(frame_line(ts, iface, record.can_id, record.data))
        else:
            out.write(event_line(ts, record.kind, record.detail))
