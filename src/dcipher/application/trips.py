"""Making the trips: cut the archive into recordings, turn each recording into the file the dashboard reads."""

import hashlib
import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import NamedTuple, Protocol

from ..domain.analysis.totals import AllTrips, TripTotals
from ..domain.cutting import ArchiveCutter, ArchivedCapture, ResumePoint, TripSpan
from ..domain.dating import ClockCalibration, TripOrigin
from ..domain.decoding import DatedRecord, DecodedTrip, decode_trip
from ..domain.describing import describe
from ..domain.signals.definitions import Definitions
from ..domain.trips import TRIP, TripDescription, TripList
from .answers import add_up, all_series, whole_trip

log = logging.getLogger("ingest")


class RenderedAnswer(NamedTuple):
    """An answer of the dashboard, compressed, and the tag that identifies its content."""

    etag: str
    compressed: bytes


@dataclass(frozen=True)
class MadeTrip:
    """Everything the file of a trip holds."""

    description: TripDescription
    decoded: DecodedTrip
    totals: TripTotals | None  # what it adds to the All trips page, None for a stationary test
    answers: dict[str, RenderedAnswer]


class Recording(NamedTuple):
    """The recording of a trip: how it is dated, its records."""

    origin: TripOrigin
    records: Iterable[DatedRecord]


class TripLibrary(Protocol):
    """The trips on disk: for each one, the recording it is drawn from and the file made of it.

    A file is current when the code and the definitions in use made it.
    """

    def holds(self, trip_id: str) -> bool:
        """Whether this identifier is used."""

    def keep_recording(self, trip_id: str, span: TripSpan) -> Recording | None:
        """Keeps the recording of a trip cut from the archive. None if a current file is already made of the same."""

    def remove(self, trip_id: str) -> None:
        """Removes a trip of the archive, its recording included."""

    def recording(self, trip_id: str) -> Recording:
        """The recording of a trip."""

    def to_make(self) -> list[str]:
        """The trips whose file is missing or not current, newest first."""

    def save(self, trip: MadeTrip) -> None:
        """Keeps the file of a trip."""

    def all(self) -> TripList:
        """The trips that have a file."""

    def totals(self, trip: TripDescription) -> TripTotals | None:
        """What a trip adds to the All trips page, None if its file is not current."""

    def content(self, trip_id: str) -> DecodedTrip:
        """The samples and the events of a trip."""

    def answer(self, trip: TripDescription, kind: str) -> RenderedAnswer | None:
        """The answer of this kind about a trip, None if its file is not current."""

    def overview(self, trips: TripList) -> RenderedAnswer | None:
        """The All trips page, None if it was not kept for exactly these trips."""

    def overview_of_another_version(self) -> RenderedAnswer | None:
        """The All trips page that other code or definitions made, None once the present ones have made theirs."""

    def save_overview(self, trips: TripList, answer: RenderedAnswer) -> None:
        """Keeps the All trips page of these trips."""


class TripMaker:
    """Makes the file of a trip from its recording: decoding, description, answers of the pages."""

    def __init__(
        self,
        library: TripLibrary,
        defs: Definitions,
        version: str,
        render: Callable[[TripDescription, DecodedTrip], dict[str, RenderedAnswer]],
    ) -> None:
        self._library = library
        self._defs = defs
        self._version = version
        self._render = render

    def make(self, trip_id: str, recording: Recording) -> DecodedTrip:
        """Writes the file of the trip drawn from `recording`, in place of the one it had."""
        decoded = decode_trip(recording.records, recording.origin, self._defs)
        self.keep(trip_id, decoded)
        return decoded

    def keep(self, trip_id: str, decoded: DecodedTrip) -> None:
        """Writes the file of a decoded trip."""
        trip = describe(trip_id, decoded, self._defs, self._revision(decoded))
        totals = TripTotals.of(whole_trip(trip, all_series(decoded))) if trip.kind == TRIP else None
        self._library.save(MadeTrip(trip, decoded, totals, self._render(trip, decoded)))
        log.info("trip %s made: %.1f km, %d samples", trip_id, trip.distance_km, trip.samples)

    def _revision(self, trip: DecodedTrip) -> str:
        digest = hashlib.sha256(f"{self._version}{trip.origin}{trip.events}".encode())
        for name, (times, values) in trip.samples.items():
            digest.update(name.encode())
            digest.update(memoryview(times))  # type: ignore[arg-type]
            digest.update(memoryview(values))  # type: ignore[arg-type]
        return digest.hexdigest()[:16]


def overview_of(trips: TripList, library: TripLibrary) -> AllTrips:
    """The sum of `trips`, computed again from its samples for a trip whose file is not current."""

    def totals(trip: TripDescription) -> TripTotals:
        return library.totals(trip) or TripTotals.of(whole_trip(trip, all_series(library.content(trip.id))))

    return add_up(trips, totals)


@dataclass
class CutState:
    """Where the cutting of a card stands: the capture to start again from, the names already given to its trips."""

    resume: ResumePoint | None = None
    names: dict[str, str] = field(default_factory=dict)  # by TripSpan.key


class Archive(Protocol):
    """The captures sent by the board."""

    def captures(self, card: str, since: str) -> Sequence[ArchivedCapture]:
        """The readable captures of a card, in order, from the one named `since` on."""


class CutLedger(Protocol):
    """Keeps where the cutting of each card stands."""

    def read(self, card: str) -> CutState:
        """The state kept, a new one for an unknown card."""

    def save(self, card: str, state: CutState) -> None:
        """Keeps `state` in place of the previous one."""


class ClockRepository(Protocol):
    """Keeps the last calibration of the vehicle's minute counter."""

    def read(self) -> ClockCalibration:
        """The last calibration, a starting value if there is none."""

    def save(self, calibration: ClockCalibration) -> None:
        """Keeps `calibration` in place of the previous one."""


class ArchiveToTrips:
    """Cuts what the archive holds of a card into trips, and makes those that are new or longer than before.

    A capture dated better than before may turn out to continue the previous trip: the trip that this capture
    had made is removed. Run again on the same archive, it changes nothing: it can be interrupted anywhere, then started
    again.
    """

    def __init__(
        self, archive: Archive, ledger: CutLedger, clock: ClockRepository, library: TripLibrary, maker: TripMaker
    ) -> None:
        self._archive = archive
        self._ledger = ledger
        self._clock = clock
        self._library = library
        self._maker = maker

    def run(self, card: str) -> None:
        """Brings the trips of this card up to date with its archive."""
        state = self._ledger.read(card)
        cutter = ArchiveCutter(self._clock.read())
        cutter.cut(self._archive.captures(card, state.resume.capture if state.resume else ""), state.resume)
        for span in cutter.spans:
            if span.key not in state.names:
                state.names[span.key] = free_name(span.when.start, self._library)
                self._ledger.save(card, state)  # before any file: started again, the trip finds its name
            self._update(state.names[span.key], span)
        found = {span.key for span in cutter.spans}
        for key in state.names.keys() - found:
            if any(span.goes_on_in(key) for span in cutter.spans):
                self._library.remove(state.names[key])
        names = {key: name for key, name in state.names.items() if key in found}
        self._ledger.save(card, CutState(cutter.resume or state.resume, names))

    def _update(self, trip_id: str, span: TripSpan) -> None:
        recording = self._library.keep_recording(trip_id, span)
        if recording is None:
            return
        reading = self._maker.make(trip_id, recording).clock_reading
        calibration = self._clock.read()
        updated = calibration.updated(reading, span.when)
        if updated is not calibration:
            self._clock.save(updated)


def free_name(start: float, library: TripLibrary) -> str:
    """The identifier of a trip, its start time (UTC); one more second if it is taken."""
    while True:
        trip_id = datetime.fromtimestamp(start, UTC).strftime("%Y%m%dT%H%M%SZ")
        if not library.holds(trip_id):
            return trip_id
        start += 1.0
