"""Port: the additive summaries of the trips."""

from typing import Protocol

from ...domain.analysis.trip_totals import TripTotals
from ...domain.trip.trip_description import TripDescription
from ...domain.trip.trip_list import TripList


class TotalsRepository(Protocol):
    """Keeps the summary of each version of a trip."""

    def find(self, trip: TripDescription) -> TripTotals | None:
        """The summary of this version of the trip, if it was kept."""

    def save(self, trip: TripDescription, totals: TripTotals) -> None:
        """Keeps the summary."""

    def forget_others(self, trips: TripList) -> None:
        """Lets go of the trips absent from `trips`: recomputed or deleted."""
