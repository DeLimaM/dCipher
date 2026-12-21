"""The captures of one card, cut into trips."""

import contextlib
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator

from ...application.ports.storage_error import StorageError
from ...application.ports.written_piece import WrittenPiece
from ...domain.dating.arrival import Arrival
from ...domain.dating.capture_chaining import CaptureChaining
from ...domain.trip.trip import Trip
from ...domain.trip.trip_cutter import BACKWARDS_S, CUT_AFTER_S
from ...domain.trip.trip_time import TripTime
from ..tripformat.trip_format_error import TripFormatError
from ..tripformat.trip_parser import TripParser
from .capture_folder import CaptureFolder
from .capture_meta import CaptureMeta
from .settled_trip import SettledTrip
from .trip_assembler import TripAssembler

SETTLE_SECONDS = 150.0  # nothing received for this long: the engine has been off for more than 2 min, trip finished

Date = Callable[[Trip, Arrival], TripTime]


class CaptureStore:
    """Cuts the captures of one card into trips, as the archive writes them.

    The archive is the only reference and is never deleted: the cutting can always start again from it.
    """

    def __init__(self, folder: CaptureFolder, trips: TripAssembler, date: Date) -> None:
        self._folder = folder
        self._trips = trips
        self._date = date
        self._lock = threading.RLock()
        self._settled: SettledTrip | None = None
        self._broken: set[str] = set()
        self._taken: dict[str, int] = {}  # bytes of each capture already cut
        self._last_received = time.time()

    def resume(self) -> None:
        """After a service restart: the state is recomputed from the last capture, then the captures whose cutting
        had not started are cut."""
        with self._exclusive():
            latest = self._folder.latest()
            meta = self._folder.meta(latest) if latest else None
            if meta is not None:
                self._resume_capture(latest, meta)
            self._catch_up(latest)

    def received(self, piece: WrittenPiece, arrival: Arrival) -> None:
        """Cuts and decodes a piece of a capture, already in the archive's file.

        The archive has already acknowledged it: an unreadable capture is only left out of the cutting. What `resume`
        already read in the archive's file is skipped.
        """
        with self._exclusive():
            name, offset, data = piece
            known = self._taken.get(name, 0)
            if known > offset:
                offset, data = known, data[known - offset :]
            if name in self._broken or not data:
                return
            try:
                if self._folder.meta(name) is None:
                    if offset:
                        raise TripFormatError("capture without its start")
                    # The whole piece: a time anchor may already be in it.
                    self._begin(name, TripParser.parse(data), arrival)
                if self._trips.capture is not None and name == self._trips.capture.name:
                    self._continue_settled(data, offset)
                    self._trips.feed(data)
                    self._taken[name] = offset + len(data)
            except TripFormatError as exc:
                self._broken.add(name)
                print(f"ingest: capture {name} left out of the cutting: {exc}", flush=True)
            self._last_received = arrival.now

    def settle(self, now: float) -> None:
        """To call regularly: the board may have lost power without saying anything."""
        with self._exclusive():
            if self._trips.trip is not None and now - self._last_received >= SETTLE_SECONDS:
                self._settled = self._trips.settle()

    def close(self) -> None:
        """Lets go of the files of the open trip, as they are: another store takes over from the archive."""
        with self._lock:
            self._trips.abandon()

    def session_ids(self) -> set[str]:
        """The trip being received: it will still change."""
        trip = self._trips.trip
        return {trip.session_id} if trip is not None and not trip.done else set()

    @contextlib.contextmanager
    def _exclusive(self) -> Iterator[None]:
        with self._lock:
            try:
                yield
            except sqlite3.OperationalError as exc:
                raise StorageError(str(exc)) from exc

    def _begin(self, name: str, capture: Trip, arrival: Arrival) -> None:
        """A new capture: dated, then attached to the open trip if its date allows it."""
        when = self._chained(capture, self._date(capture, arrival))
        self._settled = None
        # Uncertain date: impossible to know whether it extends the open trip. A start before the open trip's last
        # record: two captures badly dated against each other (one of an earlier boot dated on its reception, sent
        # with the next one), which cannot follow each other.
        if when.approximate or (self._trips.trip is not None and when.start < self._trips.last_ts - BACKWARDS_S):
            self._trips.stop()
        meta = CaptureMeta(
            capture.boot_id,
            when.start,
            when.source,
            when.approximate,
            capture.mode,
            capture.firmware,
            self._trips.state(),
        )
        self._folder.add(name, meta)
        self._trips.follow(name, meta)
        self._trips.extend(name, when.approximate)

    def _chained(self, capture: Trip, when: TripTime) -> TripTime:
        previous = self._trips.capture
        if previous is None:
            return when
        return CaptureChaining(previous.meta.boot, self._trips.last_ts).chain(capture.boot_id, when)

    def _catch_up(self, latest: str) -> None:
        """Captures the archive wrote after `latest` and that were never cut.

        The reception service cuts after acknowledging the board: a restart can lose what was still waiting, and the
        board never sends an acknowledged sector again. Dated as a capture received without the board's time, at the
        time of the file's last write.
        """
        for name in self._folder.after(latest):
            arrival = Arrival(0, 0, self._folder.written_at(name))
            offset = 0
            for block in self._folder.blocks(name):
                self.received(WrittenPiece(name, offset, block), arrival)
                offset += len(block)

    def _resume_capture(self, name: str, meta: CaptureMeta) -> None:
        self._trips.follow(name, meta)
        if meta.prior is not None:
            self._trips.restore(meta.prior)
            self._trips.extend(name, False)
        for block in self._folder.blocks(name):
            self._trips.feed(block)
            self._taken[name] = self._taken.get(name, 0) + len(block)
        if self._trips.trip is not None and self._trips.trip.done:
            # Published by settle() before the restart: the rest of the capture must be able to attach to it.
            self._settled = self._trips.settle()

    def _continue_settled(self, data: bytes, known: int) -> None:
        """Live data was only delayed: the rest of the capture extends the trip closed by settle().

        Decided on the data time, like the cutting: if the piece's first frame falls less than CUT_AFTER_S after the
        last engine speed, the trip is reopened under the same identifier and rewritten from its captures, up to the
        incoming piece (`known` bytes of the current capture).
        """
        settled, capture = self._settled, self._trips.capture
        if settled is None or capture is None or settled.capture != capture.name:
            return
        first = capture.first_frame_in(data)
        if first is None:
            return  # nothing complete in this piece: the decision waits for the next one
        self._settled = None
        if first - settled.last_engine < CUT_AFTER_S:
            self._trips.reopen(settled, known)
