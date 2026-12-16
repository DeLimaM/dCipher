"""Action: list the trips."""

from ...domain.trip.trip_list import TripList
from ..ports.trip_repository import TripRepository


class ListTrips:
    """Gives the recorded trips."""

    def __init__(self, trips: TripRepository) -> None:
        self._trips = trips

    def execute(self) -> TripList:
        """Every readable trip, newest first."""
        return self._trips.all()
