"""Port: the finished trips."""

from pathlib import Path
from typing import Protocol

from ...domain.trip.clock_reading import ClockReading
from ...domain.trip.trip_time import TripTime


class PublishedTrips(Protocol):
    """Keeps the trips the cutting has closed, each in the board's format and decoded."""

    def holds(self, session_id: str) -> bool:
        """Whether this identifier is already used."""

    def publish(self, session_id: str, built: Path, truncated: bool, when: TripTime) -> ClockReading | None:
        """Keeps the trip rebuilt in the file `built`, then decodes it; a decoding that fails leaves the original.

        Returns the trip's first reading of the vehicle's minute counter, if it was found.
        """
