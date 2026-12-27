"""A recording of the board: its frames, its events, what it says about the time."""

from dataclasses import dataclass, field
from typing import NamedTuple


class ClockReading(NamedTuple):
    """The vehicle counted `minutes`, `ms` after the start of the trip."""

    ms: int
    minutes: int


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


RX_OVERRUN = "rx_overrun"
BUS_OFF = "bus_off"
SIGNAL_DROPPED = "signal_dropped"
RING_OVERWRITE = "ring_overwrite"
TIME_ANCHOR = "time_anchor"
ARCHIVE_GAP = "archive_gap"  # whole-bus archive: records lost before this chunk
POLL_PAUSED = "poll_paused"  # a polled request that had answered went silent: asked at a long interval until it answers
POLL_RESUMED = "poll_resumed"
POLL_UNSENT = "poll_unsent"  # the board's CAN driver refused a request: the engine computer did not receive it
POLL_SENT_AGAIN = "poll_sent_again"
STOP_START = "stop_start"
SCREEN_LOG = "screen_log"  # a piece of the log of the program on the head unit
SCREEN = "screen"  # what the head unit does with the key
MIN_ANCHOR_MS = 1_577_836_800_000  # 2020: below that, the board did not have a valid time yet
ANCHOR_BYTES = 8


@dataclass(frozen=True)
class TripEvent:
    """One event of a trip file, `ms` after its start."""

    ms: int
    kind: str
    detail: str

    @property
    def anchored_start(self) -> float | None:
        """Real start time (s) of the recording, if this event is a valid time anchor."""
        if self.kind != TIME_ANCHOR:
            return None
        payload = bytes.fromhex(self.detail)
        if len(payload) != ANCHOR_BYTES or (unix_ms := int.from_bytes(payload, "little")) < MIN_ANCHOR_MS:
            return None
        return (unix_ms - self.ms) / 1000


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
