"""The answers about the trips: computed ahead, in memory, or now."""

import gzip
import json
from collections.abc import Callable, Iterable

from ...application.answers import (
    DATA,
    EVENTS,
    AnswerCache,
    AnswerContext,
    AnswerEntry,
    RenderedAnswer,
    ShowAllTrips,
    ShowTripData,
    ShowTripEvents,
    ShowTripStats,
    SignalStatuses,
)
from ...domain.signals.definitions import Definitions
from ...domain.trips import TripDescription, TripList
from ..http.cache import ResponseCache
from ..http.messages import JSON_TYPE, Response
from .presenters import AllTripsPresenter, TripDataPresenter, TripEventsPresenter, TripStatsPresenter

GZIP_LEVEL = 6  # compressed once, then served again


class TripRenderer:
    """Asks an action for its result and puts it in the form the browser reads: compact JSON."""

    def __init__(self, data: ShowTripData, stats: ShowTripStats, events: ShowTripEvents, overall: ShowAllTrips) -> None:
        self._data = data
        self._stats = stats
        self._events = events
        self._overall = overall

    def of_trip(self, trip: TripDescription, kind: str) -> RenderedAnswer:
        """The answer `kind` about the whole trip, compressed."""
        return self.compressed(self.respond(trip, kind))

    def of_all(self, trips: TripList) -> RenderedAnswer:
        """The summary of `trips`, compressed."""
        return self.compressed(self.respond_all(trips))

    def respond(self, trip: TripDescription, kind: str) -> Response:
        """The answer `kind` about the whole trip."""
        if kind == DATA:
            return self._json(TripDataPresenter().present(self._data.execute(trip)))
        if kind == EVENTS:
            return self._json(TripEventsPresenter().present(self._events.execute(trip)))
        return self.respond_window(trip, trip.start, trip.end)

    def respond_window(self, trip: TripDescription, start: float, end: float) -> Response:
        """The statistics of the trip between two instants."""
        return self._json(TripStatsPresenter().present(self._stats.execute(trip, start, end)))

    def respond_all(self, trips: TripList) -> Response:
        """The summary of `trips`."""
        return self._json(AllTripsPresenter().present(self._overall.execute(trips)))

    @staticmethod
    def compressed(response: Response) -> RenderedAnswer:
        """The form of a response kept on disk."""
        if response.gz is not None:
            return RenderedAnswer(response.etag, response.gz)
        return RenderedAnswer(response.etag, gzip.compress(response.body, GZIP_LEVEL, mtime=0))

    @staticmethod
    def _json(value: dict[str, object]) -> Response:
        body = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
        return Response.hashed(body, JSON_TYPE, GZIP_LEVEL)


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


class VersionedResponses:
    """Keeps each response for one version of its trips and one state of the statuses."""

    def __init__(self, responses: ResponseCache, statuses: SignalStatuses) -> None:
        self._responses = responses
        self._statuses = statuses

    def fetch(
        self, trips: Iterable[TripDescription], question: tuple[object, ...], compute: Callable[[], Response]
    ) -> Response:
        """The response to `question` about `trips`, computed if it is not in memory."""
        # A status can depend on the other trips (`unseen` lifted): part of the key too.
        statuses = tuple(sorted(self._statuses.current().items()))
        return self._responses.fetch((question, tuple(trip.version for trip in trips), statuses), compute)
