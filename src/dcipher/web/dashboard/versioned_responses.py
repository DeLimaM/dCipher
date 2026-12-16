"""Responses about trips, computed once."""

from collections.abc import Callable, Iterable

from ...application.trips.signal_statuses import SignalStatuses
from ...domain.trip.trip_description import TripDescription
from ..http.response import Response
from ..http.response_cache import ResponseCache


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
