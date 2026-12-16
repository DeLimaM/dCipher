"""Controller: the browser asks for a trip."""

import math
from http import HTTPStatus

from ...application.trips.answer_context import STATS
from ...application.trips.list_trips import ListTrips
from ...domain.trip.trip_description import TripDescription
from ..http.http_error import HttpError
from ..http.request import Request
from ..http.response import Response
from .trip_answers import TripAnswers
from .versioned_responses import VersionedResponses


class TripController:
    """Answers about one trip: `GET /api/session/<trip>/(data|stats|events)`, `stats` with optional bounds."""

    def __init__(self, list_trips: ListTrips, answers: TripAnswers, responses: VersionedResponses) -> None:
        self._list_trips = list_trips
        self._answers = answers
        self._responses = responses

    def get(self, request: Request) -> Response:
        """The whole trip, or its statistics between `from` and `to` (seconds since its start)."""
        session_id, kind = request.params
        trip = self._find(session_id)
        if kind == STATS and ("from" in request.query or "to" in request.query):
            window = trip.window(self._seconds(request, "from"), self._seconds(request, "to"))
            return self._responses.fetch([trip], (kind, window), lambda: self._answers.of_window(trip, *window))
        return self._responses.fetch([trip], (kind,), lambda: self._answers.of_trip(trip, kind))

    def _find(self, session_id: str) -> TripDescription:
        trip = self._list_trips.execute().find(session_id)
        if trip is None:
            raise HttpError(HTTPStatus.NOT_FOUND, "unknown session")
        return trip

    @staticmethod
    def _seconds(request: Request, name: str) -> float | None:
        """A bound of the query string, None if missing or invalid."""
        try:
            value = float(request.arg(name, ""))
        except ValueError:
            return None
        return value if math.isfinite(value) else None
