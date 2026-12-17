"""A finished trip rebuilt from the board's captures, as published."""

from pathlib import Path
from typing import BinaryIO

from ...domain.trip.trip import Trip
from ...domain.trip.trip_cutter import TAIL_S
from ...domain.trip.trip_event import TripEvent
from ...domain.trip.trip_frame import TripFrame
from ...domain.trip.trip_time import ANCHOR, CHAINED, RECEPTION, TripTime
from ..tripformat.trip_reader import TripReader
from ..tripformat.trip_writer import TripWriter
from .capture import Capture

# A capture is dated on its first chunk received, where its time anchor is often missing (written when the board
# receives the time, further on). The published trip re-dates it on that anchor, if it is no further than this from
# the time used for cutting.
REDATE_MAX_S = 90.0


class TripRebuilder:
    """Writes a finished trip in the board's format, from its captures read in blocks.

    Each capture keeps the start it was cut with; the published file re-dates it on its time anchor when that anchor
    arrived later, and a chained capture follows the shift of the previous one. The cutting state keeps the cutting
    time: a replayed trip lands on its manifests.
    """

    def __init__(self, captures: list[Capture], when: TripTime, last_engine: float) -> None:
        """The trip starts at `when`, its first engine speed, and ends a little after the last one."""
        self._captures = captures
        self._when = when
        self._end = last_engine + TAIL_S
        self._written: float | None = None  # time of the last record written

    def write(self, out: BinaryIO) -> tuple[bool, TripTime]:
        """Writes the trip into `out`; returns whether its end was cut, and the time it is published with."""
        starts = self._redated_starts()
        first, first_source = starts[0]
        published = self._when.start + first - self._captures[0].start
        header = TripReader(self._captures[0].path).header
        offset_ms = round((published - first) * 1000)
        uptime_ms = header.start_uptime_ms + offset_ms
        writer = TripWriter(out, Trip(header.mode, header.boot_id, header.session, uptime_ms, header.firmware))
        truncated = False
        for capture, (start, _) in zip(self._captures, starts, strict=True):
            truncated = self._copy(capture, start, published, writer)
        approximate = self._when.approximate and any(source == RECEPTION for _, source in starts)
        return truncated, TripTime(published, approximate, ANCHOR if first_source == ANCHOR else self._when.source)

    def _copy(self, capture: Capture, start: float, published: float, writer: TripWriter) -> bool:
        """Copies what `capture` holds of the trip, its records dated from `start`; returns whether its end was cut.

        Bounds are read at the cutting time. A capture that would overlap the previous one is pushed after it.
        """
        reader = TripReader(capture.path)
        last_frame: float | None = None
        push: float | None = None
        for record in reader:
            ts = capture.start + record.ms / 1000
            if isinstance(record, TripFrame):
                last_frame = ts
            if not self._when.start <= ts <= self._end:
                continue
            at = start + record.ms / 1000
            if push is None:
                push = max(0.0, self._written - at) if self._written is not None else 0.0
            self._written = at + push
            ms = round((self._written - published) * 1000)
            if isinstance(record, TripFrame):
                writer.add(TripFrame(ms, record.can_id, record.data))
            else:
                writer.add(TripEvent(ms, record.kind, record.detail))
        ends_inside = last_frame is not None and last_frame > self._end
        return reader.truncated and not ends_inside  # cut after the end of the trip: no effect on it

    def _redated_starts(self) -> list[tuple[float, str]]:
        """Start of each capture for the published file, and its source."""
        starts: list[tuple[float, str]] = []
        shift = 0.0
        for capture in self._captures:
            start, source = capture.start, capture.source
            if source != ANCHOR:
                anchored = self._anchored_start(capture.path)
                if anchored is not None and abs(anchored - capture.start) <= REDATE_MAX_S:
                    start, source = anchored, ANCHOR
                elif source == CHAINED:
                    start = capture.start + shift
            shift = start - capture.start
            starts.append((start, source))
        return starts

    @staticmethod
    def _anchored_start(path: Path) -> float | None:
        """Real start time of a capture, from its first valid anchor, if any."""
        events = (record for record in TripReader(path) if isinstance(record, TripEvent))
        return next((start for event in events if (start := event.anchored_start) is not None), None)
