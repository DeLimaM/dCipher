"""A way of dating a recording."""

from typing import Protocol

from ..trip.trip import Trip
from ..trip.trip_time import TripTime
from .arrival import Arrival


class DatingSource(Protocol):
    """Strategy: one of the ways `TripDater` tries."""

    def date(self, trip: Trip, arrival: Arrival) -> TripTime | None:
        """Start of `trip`, None if this source cannot tell."""
