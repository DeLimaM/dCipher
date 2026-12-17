"""What decoding a trip teaches about it."""

from dataclasses import dataclass

from ...domain.trip.clock_reading import ClockReading


@dataclass
class DecodedTrip:
    """Filled while a trip is decoded, so that a decoding that fails still gives what it read."""

    clock_reading: ClockReading | None = None
    duration_s: float = 0.0
