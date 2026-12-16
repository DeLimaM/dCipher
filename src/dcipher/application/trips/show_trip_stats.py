"""Action: show the statistics of a trip."""

from ...domain.analysis.span import Span
from ...domain.trip.trip_description import TripDescription
from ..ports.trip_repository import TripRepository
from .signal_statuses import SignalStatuses
from .trip_stats import TripStats


class ShowTripStats:
    """Computes the statistics of a trip, whole or between two instants."""

    def __init__(self, trips: TripRepository, statuses: SignalStatuses) -> None:
        self._trips = trips
        self._statuses = statuses

    def execute(self, trip: TripDescription, start: float, end: float) -> TripStats:
        """The statistics of the trip between `start` and `end`."""
        span = Span(self._trips.series(trip), start, end)
        return TripStats(
            t0=trip.start,
            start=start,
            end=end,
            indicators=span.indicators(),
            phases=span.phases.runs(),
            speed_profile=span.speed_profile(),
            gg_cloud=span.gg_cloud(),
            table=span.table(self._statuses.current()),
            band_counts=span.band_counts(),
            heat_map=span.heat_map(),
        )
