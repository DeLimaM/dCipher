"""Trips built from the captures."""

import contextlib
import os
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO

from ... import __version__
from ...domain.cutting import TAIL_S, TripCutter
from ...domain.dating import ANCHOR, CHAINED, RECEPTION, TripTime
from ...domain.recording import SCREEN_LOG, TIME_ANCHOR, Trip, TripEvent, TripFrame
from ...domain.signals.decoder import Event
from ...domain.signals.definitions import Definitions
from ..sessions.decoding import IFACE
from ..sessions.recording import FrameRecorder, RawFrame, RawLog, SessionDb, utc_iso
from ..tripformat import TripReader, TripWriter
from .folder import Capture, CaptureFolder, CaptureMeta, CurrentCapture, TripManifest, TripState

KEPT_IN_THE_FILE = (TIME_ANCHOR, SCREEN_LOG)  # events the session leaves in the trip file


class LiveSession:
    """Raw log and database that fill up as the trip arrives, readable meanwhile by the dashboard."""

    def __init__(self, sessions: Path, defs: Definitions, session_id: str, t0: float, capture: CaptureMeta) -> None:
        base = sessions / session_id
        # Recovery: the session is rebuilt from the captures, a half-written database is not continued.
        for leftover in (base.with_suffix(".sqlite"), base.with_name(f"{session_id}.sqlite-journal")):
            leftover.unlink(missing_ok=True)
        self._db = SessionDb(
            base.with_suffix(".sqlite"),
            defs,
            iface=IFACE,
            mode=capture.mode,
            raw_file=f"{session_id}.log",
            tool_version=f"{__version__} board {capture.firmware}",
            started_utc=utc_iso(t0),
            rollback_journal=True,
        )
        self._raw = RawLog(base.with_suffix(".log"))
        self._recorder = FrameRecorder(defs, self._raw, self._db, IFACE)

    def write(self, record: TripFrame | TripEvent, ts: float) -> None:
        """Adds one record, dated `ts`."""
        if isinstance(record, TripFrame):
            self._recorder.handle(RawFrame(ts, IFACE, record.can_id, False, False, record.data))
        elif record.kind not in KEPT_IN_THE_FILE:
            self._recorder.add_events([Event(ts, record.kind, record.detail)])

    def commit(self) -> None:
        """Lets the dashboard see what was added."""
        self._raw.flush()
        self._db.commit()

    def close(self) -> None:
        """Closes the files, the session still marked as unfinished."""
        self._raw.close()
        self._db.suspend()

    def abandon(self) -> None:
        """Closes the files whatever state they are in."""
        with contextlib.suppress(OSError):
            self._raw.close()
        with contextlib.suppress(OSError, sqlite3.Error):
            self._db.suspend()


@dataclass
class OpenTrip:
    """A trip whose end has not been seen: its identifier, its date, its captures so far."""

    session_id: str
    t0: float
    source: str
    approximate: bool
    captures: list[str] = field(default_factory=list)
    done: bool = False  # already published: replayed after a restart, nothing to redo
    live: LiveSession | None = None


@dataclass(frozen=True)
class SettledTrip:
    """Trip closed for lack of data: if its last capture resumes before the engine end, it continues."""

    trip: OpenTrip
    capture: str
    last_engine: float
    last_ts: float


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
                anchored = _anchored_start(capture.path)
                if anchored is not None and abs(anchored - capture.start) <= REDATE_MAX_S:
                    start, source = anchored, ANCHOR
                elif source == CHAINED:
                    start = capture.start + shift
            shift = start - capture.start
            starts.append((start, source))
        return starts


def _anchored_start(path: Path) -> float | None:
    """Real start time of a capture, from its first valid anchor, if any."""
    events = (record for record in TripReader(path) if isinstance(record, TripEvent))
    return next((start for event in events if (start := event.anchored_start) is not None), None)


Name = Callable[[float], str]  # start time → free identifier
# Trip rebuilt in a temporary file of `sessions`: identifier, file, last capture cut, time.
Publish = Callable[[str, Path, bool, TripTime], None]


class TripAssembler:
    """Cuts the records of the current capture into trips, and writes the open one.

    An open trip fills up live; at its end it is rebuilt from its captures, without the minutes spent with the engine
    off, and published.
    """

    def __init__(self, folder: CaptureFolder, sessions: Path, defs: Definitions, name: Name, publish: Publish) -> None:
        self._folder = folder
        self._sessions = sessions
        self._defs = defs
        self._name = name
        self._publish = publish
        self._cutter = TripCutter()
        self.capture: CurrentCapture | None = None
        self.trip: OpenTrip | None = None

    @property
    def last_ts(self) -> float:
        """Time of the last frame cut."""
        return self._cutter.last_ts

    def state(self) -> TripState | None:
        """What to keep of the open trip to take it up again."""
        trip = self.trip
        if trip is None:
            return None
        last_engine, last_ts = self._cutter.last_engine, self._cutter.last_ts
        return TripState(
            trip.t0, trip.source, trip.approximate, trip.session_id, list(trip.captures), last_engine, last_ts
        )

    def restore(self, state: TripState) -> None:
        """The trip that was open when the current capture started, rewritten from its captures."""
        done = self._folder.manifest(state.captures[0], state.t0).done
        self._cutter = TripCutter(True, state.last_engine, state.last_ts)
        self.trip = OpenTrip(state.session, state.t0, state.source, state.approximate, list(state.captures), done)
        if not done:
            self._open_session(self.trip)
            for capture in self.trip.captures:
                self._replay(capture)

    def reopen(self, settled: SettledTrip, known: int) -> None:
        """A settled trip goes on: rewritten from its captures, `known` bytes only of the last one."""
        trip = settled.trip
        assert trip.captures[-1] == settled.capture
        trip.done = False
        self._folder.save_manifest(trip.captures[0], trip.t0, TripManifest(trip.session_id, False))
        self.trip = trip
        self._cutter = TripCutter(True, settled.last_engine, settled.last_ts)
        self._open_session(trip)
        for capture in trip.captures[:-1]:
            self._replay(capture)
        self._replay(settled.capture, known)

    def follow(self, name: str, meta: CaptureMeta) -> None:
        """`name` is the current capture from now on."""
        self.capture = CurrentCapture(name, meta)

    def extend(self, name: str, approximate: bool) -> None:
        """The open trip, if any, goes on in the capture `name`."""
        if self.trip is not None:
            self.trip.captures.append(name)
            self.trip.approximate = self.trip.approximate or approximate

    def feed(self, data: bytes) -> None:
        """Cuts and writes what comes next in the current capture."""
        assert self.capture is not None
        for ts, record in self.capture.feed(data):
            if isinstance(record, TripFrame):
                for cut in self._cutter.feed(ts, record.can_id, record.data):
                    self._start(cut.ts) if cut.started else self._end(cut.ts)
            self._write(record, ts)
        if self.trip is not None and self.trip.live is not None:
            self.trip.live.commit()

    def stop(self) -> None:
        """The open trip, if any, ends at its last engine speed."""
        cut = self._cutter.stop()
        if cut is not None:
            self._end(cut.ts)

    def settle(self) -> SettledTrip:
        """Ends the open trip for lack of data; what is needed to reopen it."""
        trip, capture = self.trip, self.capture
        assert trip is not None and capture is not None
        self.stop()
        return SettledTrip(trip, capture.name, self._cutter.last_engine, self._cutter.last_ts)

    def abandon(self) -> None:
        """Lets go of the files of the open trip, as they are."""
        trip, self.trip = self.trip, None
        if trip is not None and trip.live is not None:
            trip.live.abandon()

    def _open_session(self, trip: OpenTrip) -> None:
        assert self.capture is not None
        trip.live = LiveSession(self._sessions, self._defs, trip.session_id, trip.t0, self.capture.meta)

    def _write(self, record: TripFrame | TripEvent, ts: float) -> None:
        if self.trip is not None and self.trip.live is not None:
            self.trip.live.write(record, ts)

    def _replay(self, capture: str, limit: int | None = None) -> None:
        """The records of a capture (its first `limit` bytes) rewritten into the open trip."""
        assert self.trip is not None
        start = self._folder.known_meta(capture).start
        for record in TripReader(self._folder.path(capture), limit):
            ts = start + record.ms / 1000
            if ts >= self.trip.t0:
                self._write(record, ts)

    def _start(self, t0: float) -> None:
        assert self.capture is not None
        name, meta = self.capture.name, self.capture.meta
        if self._folder.has_manifest(name, t0):  # replay after a restart: nothing to redo if it is published
            manifest = self._folder.manifest(name, t0)
        else:
            manifest = TripManifest(self._name(t0), False)
            self._folder.save_manifest(name, t0, manifest)
        self.trip = OpenTrip(manifest.session, t0, meta.source, meta.approximate, [name], manifest.done)
        if not manifest.done:
            self._open_session(self.trip)

    def _end(self, last_engine: float) -> None:
        trip, self.trip = self.trip, None
        if trip is None or trip.done:
            return
        assert trip.live is not None
        trip.live.close()
        built = self._sessions / f".{trip.session_id}.bin.tmp"
        cut_at = TripTime(trip.t0, trip.approximate, trip.source)
        with built.open("wb") as out:
            rebuilder = TripRebuilder(self._folder.sources(trip.captures), cut_at, last_engine)
            truncated, when = rebuilder.write(out)
            out.flush()
            os.fsync(out.fileno())
        self._publish(trip.session_id, built, truncated, when)
        self._folder.save_manifest(trip.captures[0], trip.t0, TripManifest(trip.session_id, True))
