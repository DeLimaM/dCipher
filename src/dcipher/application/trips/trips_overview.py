"""The sum of all trips, with the statuses of the moment."""

from dataclasses import dataclass

from ...domain.analysis.all_trips import AllTrips


@dataclass(frozen=True)
class TripsOverview:
    """Everything the All trips page shows."""

    total: AllTrips
    statuses: dict[str, str]
