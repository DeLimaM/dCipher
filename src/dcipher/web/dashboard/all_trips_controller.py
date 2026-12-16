"""Controller: the browser asks for the sum of all trips."""

from ...application.trips.list_trips import ListTrips
from ..http.request import Request
from ..http.response import Response
from .trip_answers import TripAnswers
from .versioned_responses import VersionedResponses


class AllTripsController:
    """Answers with the sum of the finished trips: `GET /api/overall`."""

    def __init__(self, list_trips: ListTrips, answers: TripAnswers, responses: VersionedResponses) -> None:
        self._list_trips = list_trips
        self._answers = answers
        self._responses = responses

    def get(self, _: Request) -> Response:
        """The All trips page."""
        trips = self._list_trips.execute().finished()
        return self._responses.fetch(trips, ("overall",), lambda: self._answers.of_all(trips))
