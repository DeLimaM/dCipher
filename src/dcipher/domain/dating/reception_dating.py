"""Dating on the reception time."""

from ..trip.trip import Trip
from ..trip.trip_time import RECEPTION, TripTime
from .arrival import Arrival


class ReceptionDating:
    """Last resort, the reception time: only the duration is reliable."""

    @staticmethod
    def date(trip: Trip, arrival: Arrival) -> TripTime:
        """The start if the recording had just ended when it arrived."""
        return TripTime(arrival.now - trip.duration_s, True, RECEPTION)
