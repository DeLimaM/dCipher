"""Actions of the dashboard: what each page shows, computed ahead or on demand."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import NamedTuple, Protocol

from ..domain.analysis.driving import GGCloud, HeatMap, PhaseRun, phase_runs
from ..domain.analysis.measure_catalog import COMPUTED_SIGNALS
from ..domain.analysis.series import TripSeries
from ..domain.analysis.span import MeasureRow, Span, TripIndicators
from ..domain.analysis.totals import AllTrips, TripTotals
from ..domain.signals.definitions import UNSEEN, Definitions
from ..domain.trips import TRIP, CatalogEntry, RecordedSignal, TripDescription, TripDiagnostics, TripList


class AnswerEntry(NamedTuple):
    """An answer about `subject` (a trip file, or all trips), of this `kind`; `key` changes with its content."""

    subject: str
    kind: str
    key: str


class RenderedAnswer(NamedTuple):
    """The compressed answer and the tag that identifies its content."""

    etag: str
    compressed: bytes


class AnswerCache(Protocol):
    """Keeps one answer per subject and kind: the last one saved."""

    def has(self, entry: AnswerEntry) -> bool:
        """Whether this very answer is kept."""

    def read(self, entry: AnswerEntry) -> RenderedAnswer | None:
        """The answer, None if it is missing or if its key is another one."""

    def save(self, entry: AnswerEntry, answer: RenderedAnswer) -> bool:
        """Keeps the answer. False if it could not."""

    def keep_only(self, subjects: set[str]) -> None:
        """Removes everything computed about other subjects."""


class AnswerRenderer(Protocol):
    """Computes answers, ready to send. Raises UnreadableTripError when a trip cannot be read."""

    def of_trip(self, trip: TripDescription, kind: str) -> RenderedAnswer:
        """The answer `kind` about the whole trip."""

    def of_all(self, trips: TripList) -> RenderedAnswer:
        """The summary of `trips`."""


class TotalsRepository(Protocol):
    """Keeps the summary of each version of a trip."""

    def find(self, trip: TripDescription) -> TripTotals | None:
        """The summary of this version of the trip, if it was kept."""

    def save(self, trip: TripDescription, totals: TripTotals) -> None:
        """Keeps the summary."""

    def forget_others(self, trips: TripList) -> None:
        """Lets go of the trips absent from `trips`: recomputed or deleted."""


class TripRepository(Protocol):
    """Reads the recorded trips, never changes them.

    Reading what a trip holds raises UnreadableTripError when its file cannot be read.
    """

    def all(self) -> TripList:
        """Every readable trip."""

    def files(self) -> set[str]:
        """The names of the trip files, every version of every trip."""

    def series(self, trip: TripDescription) -> TripSeries:
        """The samples of a trip, kept in memory for the next request: do not modify."""

    def series_once(self, trip: TripDescription) -> TripSeries:
        """The same samples without keeping them: going through every trip leaves the ones being viewed in memory."""

    def release_series(self) -> None:
        """Frees the samples kept in memory."""

    def store_series(self, trip: TripDescription) -> bool:
        """Keeps the samples in a form read back faster than the trip itself. False if it could not."""

    def signals(self, trip: TripDescription) -> list[RecordedSignal]:
        """The signals of a trip, as recorded."""

    def diagnostics(self, trip: TripDescription) -> TripDiagnostics:
        """Events, unanswered requests and recording rates of a trip."""


class UnreadableTripError(Exception):
    """The file of the trip is damaged, locked or unreadable."""


DATA, STATS, EVENTS = "data", "stats", "events"
TRIP_ANSWERS = (DATA, STATS, EVENTS)  # curves, indicators, diagnostics
ALL_TRIPS, OVERALL = "all-trips", "overall"
KEY_LENGTH = 24


@dataclass(frozen=True)
class AnswerContext:
    """The definitions and the statuses of the signals: an answer is valid for one context."""

    definitions: str  # their hash
    statuses: dict[str, str]

    def of_trip(self, trip: TripDescription, kind: str) -> AnswerEntry:
        """The answer `kind` about this version of the trip."""
        return AnswerEntry(trip.file, kind, self._key(trip.to_json()))

    def of_all(self, trips: TripList) -> AnswerEntry:
        """The summary of these versions of the trips."""
        return AnswerEntry(ALL_TRIPS, OVERALL, self._key([trip.version for trip in trips]))

    def _key(self, content: object) -> str:
        identity = [content, self.definitions, sorted(self.statuses.items())]
        return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:KEY_LENGTH]


@dataclass(frozen=True)
class TripData:
    """A trip, its samples and the name of its signals."""

    trip: TripDescription
    series: TripSeries
    catalog: dict[str, CatalogEntry]


@dataclass(frozen=True)
class TripEvents:
    """What happened during a trip, and the name of its signals."""

    diagnostics: TripDiagnostics
    catalog: dict[str, CatalogEntry]


@dataclass(frozen=True)
class TripStats:
    """Everything the statistics page shows between two instants; `t0`: start of the trip."""

    t0: float
    start: float
    end: float
    indicators: TripIndicators
    phases: list[PhaseRun]
    speed_profile: list[float]
    gg_cloud: GGCloud | None
    table: list[MeasureRow]
    band_counts: dict[str, list[int]]
    heat_map: HeatMap | None


@dataclass(frozen=True)
class TripsOverview:
    """Everything the All trips page shows."""

    total: AllTrips
    statuses: dict[str, str]


class TripPages:
    """What each page of the dashboard shows about the recorded trips, read with the current definitions."""

    def __init__(self, trips: TripRepository, totals: TotalsRepository, defs: Definitions | None) -> None:
        self._trips = trips
        self._totals = totals
        self._defs = defs
        self._known = {entry.name: entry for entry in defs.all_entries()} if defs else {}

    def statuses(self) -> dict[str, str]:
        """Statuses by signal, without `unseen` for the signals a trip shows changing."""
        if self._defs is None:
            return {}
        seen = {name for trip in self._trips.all() for name in trip.seen}
        return {name: status for name, status in self._defs.statuses().items() if status != UNSEEN or name not in seen}

    def context(self) -> AnswerContext:
        """What the answers given now depend on, besides the trips."""
        return AnswerContext(self._defs.sha256 if self._defs else "", self.statuses())

    def data(self, trip: TripDescription) -> TripData:
        """Every sample of the trip."""
        return TripData(trip, self._trips.series(trip), self._catalog(trip))

    def events(self, trip: TripDescription) -> TripEvents:
        """The events of the trip, with the poller's misses and refusals."""
        return TripEvents(self._trips.diagnostics(trip), self._catalog(trip))

    def stats(self, trip: TripDescription, start: float, end: float) -> TripStats:
        """The statistics of the trip between `start` and `end`."""
        span = Span(self._trips.series(trip), start, end)
        return TripStats(
            t0=trip.start,
            start=start,
            end=end,
            indicators=span.indicators(),
            phases=phase_runs(span.phases),
            speed_profile=span.speed_profile(),
            gg_cloud=span.gg_cloud(),
            table=span.table(self.statuses()),
            band_counts=span.band_counts(),
            heat_map=span.heat_map(),
        )

    def all_trips(self, trips: TripList) -> TripsOverview:
        """The sum of `trips`, without rereading the measures of those already summed up."""
        total = AllTrips()
        for trip in trips:
            total.add(trip, self.totals(trip))
        self._totals.forget_others(trips)
        return TripsOverview(total, self.statuses())

    def totals(self, trip: TripDescription) -> TripTotals:
        """What a finished trip adds to the sum, computed once per version of the trip."""
        totals = self._totals.find(trip)
        if totals is None:
            totals = TripTotals.of(Span(self._trips.series_once(trip), trip.start, trip.end))
            self._totals.save(trip, totals)
        return totals

    def _catalog(self, trip: TripDescription) -> dict[str, CatalogEntry]:
        """The signals of the trip, recorded or computed, with the labels of the current definitions."""
        statuses = self.statuses()
        signals = [*self._trips.signals(trip), *COMPUTED_SIGNALS]
        return {signal.name: self._entry(signal, statuses.get(signal.name, "")) for signal in signals}

    def _entry(self, signal: RecordedSignal, status: str) -> CatalogEntry:
        known = self._known.get(signal.name)
        label = known.label if known else signal.label or signal.name
        unit = known.unit if known else signal.unit or ""
        return CatalogEntry(signal.name, label, unit, signal.source or "", status)


SERIES_MIN_SAMPLES = 300_000  # about 20 min: below, the database is read in less than half a second


def prepare_answers(trips: TripRepository, pages: TripPages, renderer: AnswerRenderer, cache: AnswerCache) -> int:
    """Keeps what a dashboard needs for every complete trip: a finished trip no longer changes, neither do its answers.

    Run by whoever can write the folder (the NAS reception service), so that the dashboard, which only reads it, opens a
    long trip as fast as a short one. Prepares what is missing, newest trip first, and drops what is about removed
    files. Returns the number of finished trips.
    """
    context = pages.context()  # once: it goes through every trip
    unreadable = []
    for trip in trips.all().complete():
        try:
            _prepare_trip(trip, context, trips, renderer, cache)
            if trip.kind == TRIP:
                pages.totals(trip)
        except UnreadableTripError as error:
            unreadable.append(f"{trip.file} ({error})")
        finally:
            trips.release_series()  # millions of numbers: one trip in memory at a time
    cache.keep_only({ALL_TRIPS, *trips.files()})
    if unreadable:  # the others are kept; All trips waits for every trip to be readable
        raise RuntimeError(f"unreadable trips: {', '.join(unreadable)}")
    finished = trips.all().finished()
    entry = pages.context().of_all(finished)
    if not cache.has(entry):
        cache.save(entry, renderer.of_all(finished))
    return len(finished)


def _prepare_trip(
    trip: TripDescription, context: AnswerContext, trips: TripRepository, renderer: AnswerRenderer, cache: AnswerCache
) -> None:
    for kind in TRIP_ANSWERS:
        entry = context.of_trip(trip, kind)
        if not cache.has(entry):
            _check_stored(cache.save(entry, renderer.of_trip(trip, kind)), trip, kind)
    if trip.samples >= SERIES_MIN_SAMPLES:
        _check_stored(trips.store_series(trip), trip, "series")


def _check_stored(stored: bool, trip: TripDescription, kind: str) -> None:
    if not stored:  # disk full: no use computing the other trips
        raise OSError(f"cannot store {kind} of {trip.file}")
