"""Action: show the curves of a trip."""

from ...domain.trip.trip_description import TripDescription
from ..ports.trip_repository import TripRepository
from .signal_catalog import SignalCatalog
from .trip_data import TripData


class ShowTripData:
    """Gives what is needed to draw a trip."""

    def __init__(self, trips: TripRepository, catalog: SignalCatalog) -> None:
        self._trips = trips
        self._catalog = catalog

    def execute(self, trip: TripDescription) -> TripData:
        """Every sample of the trip."""
        return TripData(trip, self._trips.series(trip), self._catalog.of(trip))
