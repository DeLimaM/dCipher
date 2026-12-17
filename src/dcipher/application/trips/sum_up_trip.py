"""Action: sum up a trip."""

from ...domain.analysis.span import Span
from ...domain.analysis.trip_totals import TripTotals
from ...domain.trip.trip_description import TripDescription
from ..ports.totals_repository import TotalsRepository
from ..ports.trip_repository import TripRepository


class SumUpTrip:
    """Gives the additive summary of a finished trip, computed once per version of the trip."""

    def __init__(self, trips: TripRepository, totals: TotalsRepository) -> None:
        self._trips = trips
        self._totals = totals

    def execute(self, trip: TripDescription) -> TripTotals:
        """The summary of the whole trip."""
        totals = self._totals.find(trip)
        if totals is None:
            totals = TripTotals.of(Span(self._trips.series_once(trip), trip.start, trip.end))
            self._totals.save(trip, totals)
        return totals
