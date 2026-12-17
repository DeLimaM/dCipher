"""The answers about the trips, computed now."""

import gzip
import json

from ...application.ports.rendered_answer import RenderedAnswer
from ...application.trips.answer_context import DATA, EVENTS
from ...application.trips.show_all_trips import ShowAllTrips
from ...application.trips.show_trip_data import ShowTripData
from ...application.trips.show_trip_events import ShowTripEvents
from ...application.trips.show_trip_stats import ShowTripStats
from ...domain.trip.trip_description import TripDescription
from ...domain.trip.trip_list import TripList
from ..http.response import JSON_TYPE, Response
from .all_trips_presenter import AllTripsPresenter
from .trip_data_presenter import TripDataPresenter
from .trip_events_presenter import TripEventsPresenter
from .trip_stats_presenter import TripStatsPresenter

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
