"""An event of a trip."""

from dataclasses import dataclass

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
