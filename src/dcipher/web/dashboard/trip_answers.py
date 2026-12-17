"""The answers about the trips, ready or not."""

from ...application.ports.answer_cache import AnswerCache
from ...application.ports.answer_entry import AnswerEntry
from ...application.trips.answer_context import AnswerContext
from ...application.trips.signal_statuses import SignalStatuses
from ...domain.signals.definitions import Definitions
from ...domain.trip.trip_description import TripDescription
from ...domain.trip.trip_list import TripList
from ..http.response import JSON_TYPE, Response
from .trip_renderer import TripRenderer


class TripAnswers:
    """Gives the answer computed ahead if there is one, otherwise computes it."""

    def __init__(
        self, renderer: TripRenderer, cache: AnswerCache, statuses: SignalStatuses, defs: Definitions | None
    ) -> None:
        self._renderer = renderer
        self._cache = cache
        self._statuses = statuses
        self._defs = defs

    def of_trip(self, trip: TripDescription, kind: str) -> Response:
        """The answer `kind` about the whole trip."""
        return self._stored(self._context().of_trip(trip, kind)) or self._renderer.respond(trip, kind)

    def of_window(self, trip: TripDescription, start: float, end: float) -> Response:
        """The statistics of a part of the trip."""
        return self._renderer.respond_window(trip, start, end)

    def of_all(self, trips: TripList) -> Response:
        """The summary of `trips`, kept for the next start of the service."""
        entry = self._context().of_all(trips)
        if (stored := self._stored(entry)) is not None:
            return stored
        response = self._renderer.respond_all(trips)
        self._cache.save(entry, self._renderer.compressed(response))
        return response

    def _context(self) -> AnswerContext:
        return AnswerContext.of(self._defs, self._statuses.current())

    def _stored(self, entry: AnswerEntry) -> Response | None:
        answer = self._cache.read(entry)
        return None if answer is None else Response(content_type=JSON_TYPE, etag=answer.etag, gz=answer.compressed)
