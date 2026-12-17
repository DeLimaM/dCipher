"""Dating on the board's uptime."""

from ..trip.trip import Trip
from ..trip.trip_time import SAME_BOOT, TripTime
from .arrival import Arrival


class SameBootDating:
    """The NAS time, counted back by the board's uptime if it has not restarted since the recording."""

    @staticmethod
    def date(trip: Trip, arrival: Arrival) -> TripTime | None:
        """The start counted back, None if the board restarted."""
        if arrival.boot_id != trip.boot_id or arrival.uptime_ms < trip.start_uptime_ms:
            return None
        return TripTime(arrival.now - (arrival.uptime_ms - trip.start_uptime_ms) / 1000, False, SAME_BOOT)
