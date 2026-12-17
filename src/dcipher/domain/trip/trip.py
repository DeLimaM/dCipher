"""A trip as the board records it."""

from dataclasses import dataclass, field

from .clock_reading import ClockReading
from .trip_event import TripEvent
from .trip_frame import TripFrame


@dataclass
class Trip:
    """A recording of the board: what its header says, its frames and its events."""

    mode: str
    boot_id: int
    session: int
    start_uptime_ms: int
    firmware: str
    frames: list[TripFrame] = field(default_factory=list)
    events: list[TripEvent] = field(default_factory=list)
    truncated: bool = False

    @property
    def duration_s(self) -> float:
        """Time between the start and the last frame."""
        return self.frames[-1].ms / 1000 if self.frames else 0.0

    @property
    def clock_reading(self) -> ClockReading | None:
        """First reading of the vehicle's minute counter."""
        return next((reading for frame in self.frames if (reading := frame.clock_reading) is not None), None)

    @property
    def anchored_start(self) -> float | None:
        """Real start time (s), from the first valid anchor written by the board."""
        return next((start for event in self.events if (start := event.anchored_start) is not None), None)
