"""A frame of a trip."""

from dataclasses import dataclass

from .clock_reading import ClockReading

CLOCK_CAN_ID = 0x350  # bytes 1-3: minutes, the counter runs with the ignition off
CLOCK_MIN_BYTES = 4


@dataclass(frozen=True)
class TripFrame:
    """One CAN frame of a trip file, `ms` after its start."""

    ms: int
    can_id: int
    data: bytes

    @property
    def clock_reading(self) -> ClockReading | None:
        """The vehicle's minute counter, if this frame carries it."""
        if self.can_id != CLOCK_CAN_ID or len(self.data) < CLOCK_MIN_BYTES:
            return None
        return ClockReading(self.ms, int.from_bytes(self.data[1:4], "big"))
