"""Action: show the diagnostics of a trip."""

from ...domain.trip.trip_description import TripDescription
from ..ports.trip_repository import TripRepository
from .signal_catalog import SignalCatalog
from .trip_events import TripEvents


class ShowTripEvents:
    """Gives the events of a trip, with the poller's misses and refusals."""

    def __init__(self, trips: TripRepository, catalog: SignalCatalog) -> None:
        self._trips = trips
        self._catalog = catalog

    def execute(self, trip: TripDescription) -> TripEvents:
        """The diagnostics of the trip."""
        return TripEvents(self._trips.diagnostics(trip), self._catalog.of(trip))
