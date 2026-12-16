"""The start time of a recording."""

from ..trip.trip import Trip
from ..trip.trip_time import TripTime
from .anchor_dating import AnchorDating
from .arrival import Arrival
from .clock_calibration import ClockCalibration
from .dating_source import DatingSource
from .reception_dating import ReceptionDating
from .same_boot_dating import SameBootDating
from .vehicle_clock_dating import VehicleClockDating


class TripDater:
    """Dates a recording on the most reliable source that can tell."""

    def __init__(self, calibration: ClockCalibration | None) -> None:
        self._sources: tuple[DatingSource, ...] = (
            AnchorDating(),
            SameBootDating(),
            VehicleClockDating(calibration),
        )
        self._last_resort = ReceptionDating()

    def date(self, trip: Trip, arrival: Arrival) -> TripTime:
        """Start of `trip`, which just arrived."""
        for source in self._sources:
            if (when := source.date(trip, arrival)) is not None:
                return when
        return self._last_resort.date(trip, arrival)
