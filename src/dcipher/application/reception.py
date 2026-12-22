"""Actions of the reception: receive the archive, cut it into dated trips, publish them."""

import contextlib
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple, Protocol

from ..domain.dating import Arrival, ClockCalibration, TripDater, TripTime
from ..domain.recording import ClockReading, Trip


class ArchiveFormatError(ValueError):
    """The chunk received is not a run of sectors from this card."""


class WrittenPiece(NamedTuple):
    """`data` written at `offset` in the file of the capture `capture` (its name without `.bin`)."""

    capture: str
    offset: int
    data: bytes


@dataclass(frozen=True)
class ArchiveResult:
    """Outcome of a chunk received: next expected sector, sectors kept, already there, jumps in the sequence."""

    next_seq: int
    stored: int
    duplicate: int
    gaps: int
    written: tuple[WrittenPiece, ...] = ()


# What a chunk is made of.
SECTOR_SIZE = 4096


CARD_ID = re.compile(r"^[0-9a-f]{8}$")


class ArchiveRepository(Protocol):
    """Keeps the sectors of the board's card."""

    def receive(self, card: str, first: int, body: bytes) -> ArchiveResult:
        """Keeps the sectors of `body`, numbered from `first`, for card `card`.

        Raises ArchiveFormatError, without keeping anything, if one is wrong.
        """


class CaptureCutter(Protocol):
    """Cuts one card's captures into trips as they arrive.

    Its methods raise StorageError or OSError when the storage fails: the cutting is then in an unknown state.
    """

    def resume(self) -> None:
        """Takes the cutting up from what the archive holds."""

    def received(self, piece: WrittenPiece, arrival: Arrival) -> None:
        """Cuts what the archive just wrote."""

    def settle(self, now: float) -> None:
        """Closes the open trip if nothing has been received for long enough."""

    def close(self) -> None:
        """Lets go of the files of the open trip, as they are: another cutter takes over."""

    def session_ids(self) -> set[str]:
        """The trip being received, if any."""


class ClockRepository(Protocol):
    """Keeps the last calibration."""

    def read(self) -> ClockCalibration:
        """The last calibration, a starting value if there is none."""

    def save(self, calibration: ClockCalibration) -> None:
        """Keeps `calibration` in place of the previous one."""


class CuttingQueue(Protocol):
    """Does the cutting later, in the order it was asked."""

    def cut(self, card: str, written: Iterable[WrittenPiece], arrival: Arrival) -> None:
        """Will cut what the archive just wrote."""

    def settle(self, now: float) -> None:
        """Will close the trips silent at `now`."""

    def stop(self) -> None:
        """Returns once everything asked so far is done."""


class PublishedTrips(Protocol):
    """Keeps the trips the cutting has closed, each in the board's format and decoded."""

    def holds(self, session_id: str) -> bool:
        """Whether this identifier is already used."""

    def publish(self, session_id: str, built: Path, truncated: bool, when: TripTime) -> ClockReading | None:
        """Keeps the trip rebuilt in the file `built`, then decodes it; a decoding that fails leaves the original.

        Returns the trip's first reading of the vehicle's minute counter, if it was found.
        """


class StorageError(Exception):
    """The disk is full or a file is locked: the data is not at fault, and the same work can succeed later."""


RETRY_SECONDS = 300.0  # before a failed cutting is taken up again


class CutArchive:
    """Cuts each card's captures into trips.

    A failure that is not the capture's fault (full disk, memory) leaves the card's cutting in an unknown state: it is
    put aside, then taken up again from the archive, which holds everything.
    """

    def __init__(self, open_cutter: Callable[[str], CaptureCutter]) -> None:
        self._open_cutter = open_cutter
        self._cutters: dict[str, CaptureCutter] = {}
        self._failed: dict[str, float] = {}  # cards whose cutting failed, and when

    def resume(self, cards: Iterable[str]) -> None:
        """After a restart of the service: takes up the cutting of these cards."""
        for card in sorted(cards):
            self.cutter(card).resume()

    def execute(self, card: str, written: Iterable[WrittenPiece], arrival: Arrival) -> None:
        """Cuts what the archive just wrote.

        Can last as long as decoding a whole trip, or rewriting a reopened one: to call after acknowledging the board.
        After a failure, nothing to do here: `settle` takes the cutting up again from the archive, which has this chunk.
        """
        if card in self._failed:
            return
        with self._watched(card, arrival.now):
            cutter = self.cutter(card)
            for piece in written:
                cutter.received(piece, arrival)

    def settle(self, now: float) -> None:
        """To call regularly: the board may have lost power without saying anything."""
        for card in sorted({*self._cutters, *self._failed}):
            if card in self._failed:
                if now - self._failed[card] < RETRY_SECONDS:
                    continue
                self._recover(card, now)
            with self._watched(card, now):
                self._cutters[card].settle(now)

    def open_trips(self) -> set[str]:
        """The trips being received: they will still change."""
        # A copy: the cutting thread may add a card meanwhile.
        return set().union(*(cutter.session_ids() for cutter in list(self._cutters.values())))

    def cutter(self, card: str) -> CaptureCutter:
        """The cutter of this card, opened on first use."""
        if card not in self._cutters:
            self._cutters[card] = self._open_cutter(card)
        return self._cutters[card]

    @contextlib.contextmanager
    def _watched(self, card: str, now: float) -> Iterator[None]:
        try:
            yield
        except (StorageError, OSError, MemoryError):
            self._failed[card] = now
            raise

    def _recover(self, card: str, now: float) -> None:
        """The card's cutting starts again from the archive, as after a restart of the service."""
        with self._watched(card, now):
            if (stale := self._cutters.pop(card, None)) is not None:
                stale.close()
            self.cutter(card).resume()
        del self._failed[card]
        print(f"ingest: cutting of {card} taken up again from the archive", flush=True)


class DateCapture:
    """Dates a capture with the last calibration of the vehicle's minute counter."""

    def __init__(self, clock: ClockRepository) -> None:
        self._clock = clock

    def execute(self, capture: Trip, arrival: Arrival) -> TripTime:
        """Start of `capture`."""
        return TripDater(self._clock.read()).date(capture, arrival)


class NameTrip:
    """Names a trip after its start time (UTC)."""

    def __init__(self, trips: PublishedTrips, open_trips: Callable[[], set[str]]) -> None:
        self._trips = trips
        self._open_trips = open_trips

    def execute(self, start: float) -> str:
        """A free identifier. One more second if it is taken: two trips never overwrite each other."""
        while True:
            session_id = datetime.fromtimestamp(start, UTC).strftime("%Y%m%dT%H%M%SZ")
            if not self._trips.holds(session_id) and session_id not in self._open_trips():
                return session_id
            start += 1.0


class PublishTrip:
    """Publishes a trip, then measures the vehicle's minute counter again if the trip is well dated."""

    def __init__(self, trips: PublishedTrips, clock: ClockRepository) -> None:
        self._trips = trips
        self._clock = clock

    def execute(self, session_id: str, built: Path, truncated: bool, when: TripTime) -> None:
        """Publishes the trip rebuilt in the file `built`; `truncated`: its last record was cut."""
        reading = self._trips.publish(session_id, built, truncated, when)
        calibration = self._clock.read()
        updated = calibration.updated(reading, when)
        if updated is not calibration:
            self._clock.save(updated)


class ReceiveArchive:
    """Keeps a chunk, and has it cut into trips afterwards: the board does not wait for the cutting."""

    def __init__(self, archive: ArchiveRepository, cutting: CuttingQueue) -> None:
        self._archive = archive
        self._cutting = cutting

    def execute(self, card: str, first: int, body: bytes, arrival: Arrival) -> ArchiveResult:
        """What to acknowledge to the board."""
        result = self._archive.receive(card, first, body)
        self._cutting.cut(card, result.written, arrival)
        return result
