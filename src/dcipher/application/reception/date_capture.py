"""Action: date a capture that just arrived."""

from ...domain.dating.arrival import Arrival
from ...domain.dating.trip_dater import TripDater
from ...domain.trip.trip import Trip
from ...domain.trip.trip_time import TripTime
from ..ports.clock_repository import ClockRepository


class DateCapture:
    """Dates a capture with the last calibration of the vehicle's minute counter."""

    def __init__(self, clock: ClockRepository) -> None:
        self._clock = clock

    def execute(self, capture: Trip, arrival: Arrival) -> TripTime:
        """Start of `capture`."""
        return TripDater(self._clock.read()).date(capture, arrival)
