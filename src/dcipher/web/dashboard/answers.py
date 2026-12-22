"""The answers about the trips: in memory, kept on disk, or computed now."""

import gzip
import json
from collections.abc import Callable, Iterable

from ...application.answers import DATA, EVENTS, AnswerCache, AnswerEntry, RenderedAnswer, TripPages
from ...domain.trips import TripDescription, TripList
from ..http.cache import ResponseCache
from ..http.messages import JSON_TYPE, Response, content_tag
from .presenters import present_all_trips, present_data, present_events, present_stats

GZIP_LEVEL = 6  # compressed once, then served again


def render(value: dict[str, object]) -> RenderedAnswer:
    """`value` in the form the browser reads: compact JSON, compressed."""
    body = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    return RenderedAnswer(content_tag(body), gzip.compress(body, GZIP_LEVEL, mtime=0))


class TripRenderer:
    """Computes the answers about the trips, ready to send."""

    def __init__(self, pages: TripPages) -> None:
        self._pages = pages

    def of_trip(self, trip: TripDescription, kind: str) -> RenderedAnswer:
        """The answer `kind` about the whole trip."""
        if kind == DATA:
            return render(present_data(self._pages.data(trip)))
        if kind == EVENTS:
            return render(present_events(self._pages.events(trip)))
        return self.of_window(trip, trip.start, trip.end)

    def of_window(self, trip: TripDescription, start: float, end: float) -> RenderedAnswer:
        """The statistics of the trip between two instants."""
        return render(present_stats(self._pages.stats(trip, start, end)))

    def of_all(self, trips: TripList) -> RenderedAnswer:
        """The summary of `trips`."""
        return render(present_all_trips(self._pages.all_trips(trips)))


class TripAnswers:
    """Gives each answer from memory, else from the disk if it was computed ahead, else computes it."""

    def __init__(self, pages: TripPages, renderer: TripRenderer, stored: AnswerCache, memory: ResponseCache) -> None:
        self._pages = pages
        self._renderer = renderer
        self._stored = stored
        self._memory = memory

    def of_trip(self, trip: TripDescription, kind: str) -> Response:
        """The answer `kind` about the whole trip."""

        def answer() -> RenderedAnswer:
            return self._stored.read(self._pages.context().of_trip(trip, kind)) or self._renderer.of_trip(trip, kind)

        return self._remembered([trip], (kind,), answer)

    def of_window(self, trip: TripDescription, start: float, end: float) -> Response:
        """The statistics of a part of the trip."""
        return self._remembered([trip], ("window", start, end), lambda: self._renderer.of_window(trip, start, end))

    def of_all(self, trips: TripList) -> Response:
        """The summary of `trips`, kept for the next start of the service."""

        def answer() -> RenderedAnswer:
            entry: AnswerEntry = self._pages.context().of_all(trips)
            if (stored := self._stored.read(entry)) is not None:
                return stored
            computed = self._renderer.of_all(trips)
            self._stored.save(entry, computed)
            return computed

        return self._remembered(trips, ("overall",), answer)

    def _remembered(
        self, trips: Iterable[TripDescription], question: tuple[object, ...], answer: Callable[[], RenderedAnswer]
    ) -> Response:
        """The response to `question` for one version of its trips and one state of the statuses."""
        # A status can depend on the other trips (`unseen` lifted): part of the key too.
        statuses = tuple(sorted(self._pages.statuses().items()))
        key = (question, tuple(trip.version for trip in trips), statuses)

        def respond() -> Response:
            etag, compressed = answer()
            return Response(content_type=JSON_TYPE, etag=etag, gz=compressed)

        return self._memory.fetch(key, respond)
