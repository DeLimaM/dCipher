"""Action: show the sum of all trips."""

from ...domain.analysis.all_trips import AllTrips
from ...domain.trip.trip_list import TripList
from ..ports.totals_repository import TotalsRepository
from .signal_statuses import SignalStatuses
from .sum_up_trip import SumUpTrip
from .trips_overview import TripsOverview


class ShowAllTrips:
    """Adds up the summaries of the trips, without rereading their measures."""

    def __init__(self, sum_up: SumUpTrip, totals: TotalsRepository, statuses: SignalStatuses) -> None:
        self._sum_up = sum_up
        self._totals = totals
        self._statuses = statuses

    def execute(self, trips: TripList) -> TripsOverview:
        """The sum of `trips`."""
        total = AllTrips()
        for trip in trips:
            total.add(trip, self._sum_up.execute(trip))
        self._totals.forget_others(trips)
        return TripsOverview(total, self._statuses.current())
