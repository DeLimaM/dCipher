"""Action: publish a trip the cutting just closed."""

from pathlib import Path

from ...domain.trip.trip_time import TripTime
from ..ports.clock_repository import ClockRepository
from ..ports.published_trips import PublishedTrips


class PublishTrip:
    """Publishes a trip, then measures the vehicle's minute counter again if the trip is well dated."""

    def __init__(self, trips: PublishedTrips, clock: ClockRepository) -> None:
        self._trips = trips
        self._clock = clock

    def execute(self, session_id: str, built: Path, truncated: bool, when: TripTime) -> None:
        """Publishes the trip rebuilt in the file `built`; `truncated`: its last record was cut."""
        reading = self._trips.publish(session_id, built, truncated, when)
        calibration = self._clock.read()
        updated = calibration.updated(reading, when)
        if updated is not calibration:
            self._clock.save(updated)
