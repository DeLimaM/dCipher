"""Action: give a new trip its identifier."""

from collections.abc import Callable
from datetime import UTC, datetime

from ..ports.published_trips import PublishedTrips


class NameTrip:
    """Names a trip after its start time (UTC)."""

    def __init__(self, trips: PublishedTrips, open_trips: Callable[[], set[str]]) -> None:
        self._trips = trips
        self._open_trips = open_trips

    def execute(self, start: float) -> str:
        """A free identifier. One more second if it is taken: two trips never overwrite each other."""
        while True:
            session_id = datetime.fromtimestamp(start, UTC).strftime("%Y%m%dT%H%M%SZ")
            if not self._trips.holds(session_id) and session_id not in self._open_trips():
                return session_id
            start += 1.0
