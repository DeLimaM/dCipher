"""Action: compute the answers of the dashboard ahead."""

from ...domain.signals.definitions import Definitions
from ...domain.trip.trip_description import TRIP, TripDescription
from ..ports.answer_cache import AnswerCache
from ..ports.answer_renderer import AnswerRenderer
from ..ports.trip_repository import TripRepository
from ..ports.unreadable_trip_error import UnreadableTripError
from .answer_context import ALL_TRIPS, TRIP_ANSWERS, AnswerContext
from .signal_statuses import SignalStatuses
from .sum_up_trip import SumUpTrip

SERIES_MIN_SAMPLES = 300_000  # about 20 min: below, the database is read in less than half a second


class PrepareAnswers:
    """Keeps what a dashboard needs for every complete trip: a finished trip no longer changes, neither do its answers.

    Run by whoever can write the folder (the NAS reception service), so that the dashboard, which only reads it, opens a
    long trip as fast as a short one.
    """

    def __init__(
        self,
        trips: TripRepository,
        statuses: SignalStatuses,
        defs: Definitions | None,
        sum_up: SumUpTrip,
        renderer: AnswerRenderer,
        cache: AnswerCache,
    ) -> None:
        self._trips = trips
        self._statuses = statuses
        self._defs = defs
        self._sum_up = sum_up
        self._renderer = renderer
        self._cache = cache

    def execute(self) -> int:
        """Prepares what is missing, newest trip first, and drops what is about removed files.

        Returns the number of finished trips.
        """
        context = self._context()  # once: it goes through every trip
        unreadable = []
        for trip in self._trips.all().complete():
            try:
                self._prepare(trip, context)
            except UnreadableTripError as error:
                unreadable.append(f"{trip.file} ({error})")
            finally:
                self._trips.release_series()  # millions of numbers: one trip in memory at a time
        self._cache.keep_only({ALL_TRIPS, *self._trips.files()})
        if unreadable:  # the others are kept; All trips waits for every trip to be readable
            raise RuntimeError(f"unreadable trips: {', '.join(unreadable)}")
        return self._prepare_all_trips()

    def _prepare(self, trip: TripDescription, context: AnswerContext) -> None:
        for kind in TRIP_ANSWERS:
            entry = context.of_trip(trip, kind)
            if not self._cache.has(entry):
                self._check(self._cache.save(entry, self._renderer.of_trip(trip, kind)), trip, kind)
        if trip.samples >= SERIES_MIN_SAMPLES:
            self._check(self._trips.store_series(trip), trip, "series")
        if trip.kind == TRIP:
            self._sum_up.execute(trip)

    def _prepare_all_trips(self) -> int:
        trips = self._trips.all().finished()
        entry = self._context().of_all(trips)
        if not self._cache.has(entry):
            self._cache.save(entry, self._renderer.of_all(trips))
        return len(trips)

    def _context(self) -> AnswerContext:
        return AnswerContext.of(self._defs, self._statuses.current())

    @staticmethod
    def _check(stored: bool, trip: TripDescription, kind: str) -> None:
        if not stored:  # disk full: no use computing the other trips
            raise OSError(f"cannot store {kind} of {trip.file}")
