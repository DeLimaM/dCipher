"""Where trips start and end: the project's only rule, applied on the NAS, in absolute time.

The board has no notion of a trip: it sends captures. A trip starts at the first engine speed seen and ends when
the engine has stayed off long enough, whether the stop is visible in the frames or the data is missing.
A power cut is therefore not the end of a trip: the next capture continues it if it arrives in time.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from typing import NamedTuple, Protocol

from .dating import ANCHOR, Arrival, CaptureFacts, ClockCalibration, TripOrigin, TripTime, chain, date_capture
from .recording import RecordingHeader, TripEvent, TripFrame


class Cut(NamedTuple):
    """Start or end of a trip at time `ts`."""

    started: bool  # otherwise: end
    ts: float


RPM_CAN_ID = 0x186  # broadcast frame, kept at 10 Hz by the board
RPM_RUNNING = 300.0
CUT_AFTER_S = 120.0  # zero engine speed for 2 min: trip finished (start/stop cuts for less)
TAIL_S = 5.0  # kept after the last engine speed seen: the engine stop stays visible
BACKWARDS_S = 1.0  # time going back more than this: badly dated captures, not stitched together


@dataclass
class TripCutter:
    """Cuts a stream of frames in absolute time into trips."""

    in_trip: bool = False
    last_engine: float = 0.0
    last_ts: float = 0.0

    def stop(self) -> Cut | None:
        """No more data to wait for, or captures impossible to stitch: the open trip stops there."""
        if not self.in_trip:
            return None
        self.in_trip = False
        return Cut(False, self.last_engine)

    def goes_on(self, when: TripTime) -> bool:
        """Whether the open trip can go on in a capture dated `when`.

        An uncertain date gives no answer; a capture that starts before the last frame is badly dated against the trip.
        """
        return not when.approximate and self.last_ts - BACKWARDS_S <= when.start < self.last_engine + CUT_AFTER_S

    def feed(self, ts: float, can_id: int, data: bytes) -> list[Cut]:
        """Trip starts and ends caused by one frame."""
        cuts = []
        if self.in_trip and (ts - self.last_engine >= CUT_AFTER_S or ts < self.last_ts - BACKWARDS_S):
            ended = self.stop()
            assert ended is not None
            cuts.append(ended)
        self.last_ts = ts
        if can_id == RPM_CAN_ID and len(data) >= 2 and int.from_bytes(data[:2], "big") / 8 >= RPM_RUNNING:
            if not self.in_trip:
                self.in_trip = True
                cuts.append(Cut(True, ts))
            self.last_engine = ts
        return cuts


class ArchivedCapture(Protocol):
    """A capture of the archive; `truncated`, once read: its last record was cut."""

    @property
    def name(self) -> str:
        """Its name; captures come in the order of their names."""

    @property
    def header(self) -> RecordingHeader:
        """Its header: what precedes its records."""

    @property
    def arrival(self) -> Arrival:
        """How its first sectors arrived."""

    @property
    def truncated(self) -> bool:
        """Whether the last reading ended inside a record."""

    def __iter__(self) -> Iterator[TripFrame | TripEvent]:
        """Its records, in order."""


@dataclass
class TripSpan:
    """A trip found in the archive: the captures that hold it, each with its start, and where it ends."""

    key: str  # capture and time in it of the first engine speed: the same whatever the date given to the capture
    when: TripTime
    captures: list[tuple[ArchivedCapture, float]]
    end: float = 0.0

    @property
    def header(self) -> RecordingHeader:
        """The header of the recording of the trip alone."""
        capture, start = self.captures[0]
        header = capture.header
        return replace(header, start_uptime_ms=header.start_uptime_ms + round((self.when.start - start) * 1000))

    @property
    def origin(self) -> TripOrigin:
        """How the trip is dated; whether its end was cut, once `records` is read."""
        return TripOrigin(*self.when, truncated=self._truncated)

    _truncated: bool = field(default=False, init=False)

    def goes_on_in(self, key: str) -> bool:
        """Whether the capture where the trip `key` started now goes on with this one."""
        capture_name, _, _ = key.partition("-")
        return any(capture.name == capture_name for capture, _ in self.captures[1:])

    def records(self) -> Iterator[TripFrame | TripEvent]:
        """The records of the trip, in milliseconds since its start."""
        for capture, start in self.captures:
            last_frame = 0.0
            for record in capture:
                ts = start + record.ms / 1000
                if isinstance(record, TripFrame):
                    last_frame = ts
                if self.when.start <= ts <= self.end:
                    yield replace(record, ms=round((ts - self.when.start) * 1000))
            self._truncated = capture.truncated and last_frame <= self.end  # cut after the trip: no effect on it


class ResumePoint(NamedTuple):
    """A capture and its date: no trip that can still change starts before it."""

    capture: str
    when: TripTime


class ArchiveCutter:
    """Finds the trips of a run of captures.

    It holds nothing from one run to the next: given the archive from a `ResumePoint` on, it finds the same trips again,
    longer if more of them has arrived since.
    """

    def __init__(self, calibration: ClockCalibration) -> None:
        self.spans: list[TripSpan] = []
        self.resume: ResumePoint | None = None
        self._calibration = calibration
        self._cutter = TripCutter()
        self._previous_boot: int | None = None

    def cut(self, captures: Sequence[ArchivedCapture], resume: ResumePoint | None) -> None:
        """Goes through `captures`, in order. That of `resume` keeps its date, unless its time anchor came since."""
        for position, capture in enumerate(captures):
            when = self._date(capture)
            if resume is not None and capture.name == resume.capture and when.source != ANCHOR:
                when = resume.when
            if not self._cutter.goes_on(when):
                self._end(self._cutter.stop())
            if self._cutter.in_trip:
                self.spans[-1].captures.append((capture, when.start))
            elif self.resume is None or when.source == ANCHOR or position < len(captures) - 1:
                # A capture still being received can be dated again: the trip before it is not settled yet.
                self.resume = ResumePoint(capture.name, when)
            self._cut_records(capture, when)
            self._previous_boot = capture.header.boot_id
        self._end(self._cutter.stop())

    def _date(self, capture: ArchivedCapture) -> TripTime:
        facts = CaptureFacts.of(capture.header, capture, capture.arrival)
        when = date_capture(facts, capture.arrival, self._calibration)
        return chain(when, facts.boot_id, self._previous_boot, self._cutter.last_ts)

    def _cut_records(self, capture: ArchivedCapture, when: TripTime) -> None:
        for record in capture:
            if not isinstance(record, TripFrame):
                continue
            ts = when.start + record.ms / 1000
            for cut in self._cutter.feed(ts, record.can_id, record.data):
                if cut.started:
                    key = f"{capture.name}-{record.ms}"
                    self.spans.append(TripSpan(key, when._replace(start=cut.ts), [(capture, when.start)]))
                else:
                    self._end(cut)

    def _end(self, cut: Cut | None) -> None:
        if cut is not None:
            self.spans[-1].end = cut.ts + TAIL_S
