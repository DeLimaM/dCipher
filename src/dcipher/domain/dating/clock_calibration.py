"""The vehicle's minute counter against real time."""

from __future__ import annotations

from dataclasses import dataclass

from ..trip.clock_reading import ClockReading
from ..trip.trip_time import ANCHOR, SAME_BOOT, TripTime

CLOCK_RESET_SECONDS = 86400.0  # a jump larger than this: the counter was reset


@dataclass(frozen=True)
class ClockCalibration:
    """Real time = `offset_s` + counter minutes × 60, as last measured when the counter read `minutes`.

    The counter drifts: each well-dated trip measures the offset again.
    """

    offset_s: float
    minutes: int = 0

    def start_of(self, reading: ClockReading) -> float:
        """Real start time of the recording `reading` comes from."""
        return self.offset_s + reading.minutes * 60 - reading.ms / 1000

    def updated(self, reading: ClockReading | None, when: TripTime) -> ClockCalibration:
        """The calibration after a trip dated `when`: itself if that trip teaches nothing.

        An old trip sent again must not move the calibration back.
        """
        if reading is None or when.source not in (ANCHOR, SAME_BOOT):
            return self
        offset = when.start + reading.ms / 1000 - reading.minutes * 60
        if reading.minutes < self.minutes and abs(offset - self.offset_s) <= CLOCK_RESET_SECONDS:
            return self
        return ClockCalibration(offset, reading.minutes)
