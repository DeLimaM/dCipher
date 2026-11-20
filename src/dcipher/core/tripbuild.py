"""A finished trip rebuilt from the board's captures, as published.

Each capture keeps the start it was cut with; the published file re-dates it on its time anchor when that anchor
arrived later, and a chained capture follows the shift of the previous one. Captures are read in blocks.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from .tripcut import TAIL_S
from .tripfile import (
    ANCHOR,
    CHAINED,
    RECEPTION,
    Trip,
    TripEvent,
    TripFrame,
    TripReader,
    TripTime,
    TripWriter,
    anchor_start,
)

# A capture is dated on its first chunk received, where its time anchor is often missing (written when the board
# receives the time, further on). The published trip re-dates it on that anchor, if it is no further than this from
# the time used for cutting.
REDATE_MAX_S = 90.0


@dataclass(frozen=True)
class Capture:
    """A capture of the trip: its file, and the start and time source it was cut with."""

    path: Path
    start: float
    source: str


def anchored_start(path: Path) -> float | None:
    """Real start time of a trip file, from its first valid anchor, if any."""
    return next((s for record in TripReader(path) if (s := anchor_start(record)) is not None), None)


def redated(captures: list[Capture]) -> list[tuple[float, str]]:
    """Start of each capture for the published file, and its source.

    The capture's time anchor if it arrived after the capture was dated; a chained capture follows the offset of the
    previous one. The cutting state keeps the cutting time: a replayed trip lands on its manifests.
    """
    starts: list[tuple[float, str]] = []
    shift = 0.0
    for capture in captures:
        start, source = capture.start, capture.source
        new = start
        if source != ANCHOR:
            anchored = anchored_start(capture.path)
            if anchored is not None and abs(anchored - start) <= REDATE_MAX_S:
                new, source = anchored, ANCHOR
            elif source == CHAINED:
                new = start + shift
        shift = new - start
        starts.append((new, source))
    return starts


def write_trip(
    captures: list[Capture], t0: float, approximate: bool, source: str, last_engine: float, out: BinaryIO
) -> tuple[bool, TripTime]:
    """The trip found in its captures, from the first engine speed (`t0`) to the last plus a little.

    Bounds are read at the cutting time, records are written at the re-dated time (`redated`); a capture that would
    overlap the previous one is pushed after it. Returns whether the end was cut, and the time of the published trip.
    """
    end = last_engine + TAIL_S
    starts = redated(captures)
    first, first_source = starts[0]
    published_t0 = t0 + first - captures[0].start
    approximate = approximate and any(src == RECEPTION for _, src in starts)
    writer: TripWriter | None = None
    truncated = False
    written: float | None = None
    for capture, (shifted, _) in zip(captures, starts, strict=True):
        reader = TripReader(capture.path)
        if writer is None:
            h = reader.header
            offset_ms = round((published_t0 - shifted) * 1000)
            writer = TripWriter(out, Trip(h.mode, h.boot_id, h.session, h.start_uptime_ms + offset_ms, h.firmware))
        last_frame = None
        push: float | None = None
        for record in reader:
            ts = capture.start + record.ms / 1000
            if isinstance(record, TripFrame):
                last_frame = ts
            if not t0 <= ts <= end:
                continue
            at = shifted + record.ms / 1000
            if push is None:
                push = max(0.0, written - at) if written is not None else 0.0
            written = at + push
            ms = round((written - published_t0) * 1000)
            if isinstance(record, TripFrame):
                writer.add(TripFrame(ms, record.can_id, record.data))
            else:
                writer.add(TripEvent(ms, record.kind, record.detail))
        ends_inside = last_frame is not None and last_frame > end
        truncated = reader.truncated and not ends_inside  # cut after the end of the trip: no effect on it
    return truncated, TripTime(published_t0, approximate, first_source if first_source == ANCHOR else source)
