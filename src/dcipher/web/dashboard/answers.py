"""The answers about the trips: in memory, in the file of the trip, or computed now."""

import gzip
import json
from collections.abc import Callable
from functools import lru_cache

from ...application.answers import TripData, TripEvents, TripStats, all_series, catalog_of, whole_trip
from ...application.trips import RenderedAnswer, TripLibrary, overview_of
from ...domain.analysis.series import TripSeries
from ...domain.analysis.span import Span
from ...domain.decoding import DecodedTrip
from ...domain.signals.definitions import Definitions
from ...domain.trips import TripDescription, TripList
from ..http.cache import ResponseCache
from ..http.messages import JSON_TYPE, Response, content_tag
from .presenters import present_all_trips, present_data, present_events, present_stats

DATA, STATS, EVENTS = "data", "stats", "events"  # curves, indicators, diagnostics
GZIP_LEVEL = 6  # compressed once, then served again


def render(value: dict[str, object]) -> RenderedAnswer:
    """`value` in the form the browser reads: compact JSON, compressed."""
    body = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
    return RenderedAnswer(content_tag(body), gzip.compress(body, GZIP_LEVEL, mtime=0))


def render_trip(trip: TripDescription, decoded: DecodedTrip, defs: Definitions) -> dict[str, RenderedAnswer]:
    """The answers about a whole trip, by kind."""
    series = all_series(decoded)
    return {
        DATA: render(present_data(TripData(trip, series, catalog_of(decoded, defs)))),
        STATS: render(present_stats(TripStats.of(trip, whole_trip(trip, series)))),
        EVENTS: render(present_events(TripEvents.of(decoded, defs))),
    }


def render_overview(trips: TripList, library: TripLibrary) -> RenderedAnswer:
    """The All trips page."""
    return render(present_all_trips(overview_of(trips, library)))


SERIES_IN_MEMORY = 2  # trips whose statistics are asked over one part, then another


class TripAnswers:
    """Gives each answer from memory, else from the file of the trip, else computes it."""

    def __init__(self, library: TripLibrary, defs: Definitions, memory: ResponseCache) -> None:
        self._library = library
        self._defs = defs
        self._memory = memory
        self._series = lru_cache(SERIES_IN_MEMORY)(self._read_series)

    def of_trip(self, trip: TripDescription, kind: str) -> Response:
        """The answer `kind` about the whole trip."""

        def answer() -> RenderedAnswer:
            kept = self._library.answer(trip, kind)
            return kept or render_trip(trip, self._library.content(trip.id), self._defs)[kind]

        return self._remembered((kind, trip.revision), answer)

    def of_window(self, trip: TripDescription, start: float, end: float) -> Response:
        """The statistics of a part of the trip."""

        def answer() -> RenderedAnswer:
            return render(present_stats(TripStats.of(trip, Span(self._series(trip.id, trip.revision), start, end))))

        return self._remembered(("window", trip.revision, start, end), answer)

    def of_all(self, trips: TripList) -> Response:
        """The summary of `trips`.

        While the trips are made again after a change of code or definitions, the previous page: computing it from the
        samples of every trip takes minutes.
        """

        def answer() -> RenderedAnswer:
            kept = self._library.overview(trips) or self._library.overview_of_another_version()
            return kept or render_overview(trips, self._library)

        return self._remembered(("overall", *(trip.revision for trip in trips)), answer)

    def _read_series(self, trip_id: str, _revision: str) -> TripSeries:
        return all_series(self._library.content(trip_id))

    def _remembered(self, key: tuple[object, ...], answer: Callable[[], RenderedAnswer]) -> Response:
        def respond() -> Response:
            etag, compressed = answer()
            return Response(content_type=JSON_TYPE, etag=etag, gz=compressed)

        return self._memory.fetch(key, respond)
