"""Dating on the board's own clock."""

from ..trip.trip import Trip
from ..trip.trip_time import ANCHOR, TripTime
from .arrival import Arrival


class AnchorDating:
    """The time anchor the board wrote in the recording."""

    @staticmethod
    def date(trip: Trip, arrival: Arrival) -> TripTime | None:
        """The anchored start, unless it is in the future."""
        start = trip.anchored_start
        return TripTime(start, False, ANCHOR) if start is not None and arrival.allows(start) else None
