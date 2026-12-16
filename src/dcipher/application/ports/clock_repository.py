"""Port: the calibration of the vehicle's minute counter."""

from typing import Protocol

from ...domain.dating.clock_calibration import ClockCalibration


class ClockRepository(Protocol):
    """Keeps the last calibration."""

    def read(self) -> ClockCalibration:
        """The last calibration, a starting value if there is none."""

    def save(self, calibration: ClockCalibration) -> None:
        """Keeps `calibration` in place of the previous one."""
