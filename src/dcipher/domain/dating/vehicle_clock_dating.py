"""Dating on the vehicle's minute counter."""

from ..trip.trip import Trip
from ..trip.trip_time import VEHICLE_CLOCK, TripTime
from .arrival import Arrival
from .clock_calibration import ClockCalibration

MAX_AGE_SECONDS = 2 * 365 * 86400.0  # counter reset (battery?): the computed date would be absurd


class VehicleClockDating:
    """The vehicle's minute counter, to the nearest minute, once its offset to real time is known."""

    def __init__(self, calibration: ClockCalibration | None) -> None:
        self._calibration = calibration

    def date(self, trip: Trip, arrival: Arrival) -> TripTime | None:
        """The start read on the counter, None without a reading or if the date is absurd."""
        reading = trip.clock_reading
        if self._calibration is None or reading is None:
            return None
        start = self._calibration.start_of(reading)
        if start < arrival.now - MAX_AGE_SECONDS or not arrival.allows(start):
            return None
        return TripTime(start, False, VEHICLE_CLOCK)
