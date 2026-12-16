"""The open trip, filled record by record until its end is seen."""

import os
from collections.abc import Callable
from pathlib import Path

from ...domain.signals.definitions import Definitions
from ...domain.trip.trip_cutter import TripCutter
from ...domain.trip.trip_event import TripEvent
from ...domain.trip.trip_frame import TripFrame
from ...domain.trip.trip_time import TripTime
from ..tripformat.trip_reader import TripReader
from .capture_folder import CaptureFolder
from .capture_meta import CaptureMeta
from .current_capture import CurrentCapture
from .live_session import LiveSession
from .open_trip import OpenTrip
from .settled_trip import SettledTrip
from .trip_manifest import TripManifest
from .trip_rebuilder import TripRebuilder
from .trip_state import TripState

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
