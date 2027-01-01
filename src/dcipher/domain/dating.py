"""Dating: when a recording received from the board really started."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import NamedTuple

from .recording import ClockReading, RecordingHeader, TripEvent, TripFrame

# Where the start time of a recording comes from, most reliable first.
ANCHOR = "anchor"
SAME_BOOT = "same_boot"
CHAINED = "chained"
VEHICLE_CLOCK = "vehicle_clock"
RECEPTION = "reception"


class TripTime(NamedTuple):
    """Start of a trip: time, whether it is approximate, where it comes from."""

    start: float
    approximate: bool
    source: str


class TripOrigin(NamedTuple):
    """How a trip is dated, and whether its last record was cut."""

    start: float
    approximate: bool = False
    source: str = RECEPTION
    truncated: bool = False


MAX_AHEAD_SECONDS = 3600.0  # a start in the future: wrong source, not trusted
MAX_AGE_SECONDS = 2 * 365 * 86400.0  # counter reset (battery?): the computed date would be absurd
CLOCK_RESET_SECONDS = 86400.0  # a jump larger than this: the counter was reset
# Board restarted with the engine running: its next capture starts ~4 s after the last record of the previous one
# (boot, then bus reopened).
CHAIN_GAP_S = 4.0
# Allowed gap between the chained time and the vehicle minute counter: one-minute resolution, plus calibration drift.
# Beyond that, the board stayed off longer than a restart: no chaining.
CHAIN_TOLERANCE_S = 90.0


@dataclass(frozen=True)
class Arrival:
    """The NAS time `now`, and the board's: boot `boot_id`, `uptime_ms` after it (0 and 0 if the board did not send
    them)."""

    boot_id: int
    uptime_ms: int
    now: float

    def allows(self, start: float) -> bool:
        """Whether a recording that just arrived can have started at `start`."""
        return start <= self.now + MAX_AHEAD_SECONDS


@dataclass(frozen=True)
class CaptureFacts:
    """The sources of date found in a capture."""

    boot_id: int
    start_uptime_ms: int
    anchored_start: float | None = None  # real start time, from the first time anchor that can be right
    clock_reading: ClockReading | None = None
    duration_s: float = 0.0

    @classmethod
    def of(cls, header: RecordingHeader, records: Iterable[TripFrame | TripEvent], arrival: Arrival) -> CaptureFacts:
        """Reads the records up to the time anchor, which makes the rest useless; all of them without any."""
        reading, last_ms = None, 0
        for record in records:
            if isinstance(record, TripFrame):
                reading, last_ms = reading or record.clock_reading, record.ms
            elif (start := record.anchored_start) is not None and arrival.allows(start):
                return cls(header.boot_id, header.start_uptime_ms, start)
        return cls(header.boot_id, header.start_uptime_ms, None, reading, last_ms / 1000)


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


def date_capture(capture: CaptureFacts, arrival: Arrival, calibration: ClockCalibration) -> TripTime:
    """Start of a capture, from the most reliable source available."""
    if capture.anchored_start is not None:
        return TripTime(capture.anchored_start, False, ANCHOR)
    return (
        _from_same_boot(capture, arrival)
        or _from_vehicle_clock(capture, arrival, calibration)
        # Last resort, as if the recording had just ended: only the duration is reliable.
        or TripTime(arrival.now - capture.duration_s, True, RECEPTION)
    )


def chain(when: TripTime, boot_id: int, previous_boot: int | None, previous_end: float) -> TripTime:
    """`when`, or the time right after the previous capture if the board restarted in between.

    A board that restarts on the road often sends its capture after another restart, hence without an exact time: to
    the nearest minute, it would overlap its neighbours or leave a gap, and the trip would be cut. The minute counter,
    its only source, must confirm the chaining.
    """
    if when.source != VEHICLE_CLOCK or previous_boot in (None, boot_id) or not previous_end:
        return when
    start = previous_end + CHAIN_GAP_S
    return when if abs(start - when.start) > CHAIN_TOLERANCE_S else TripTime(start, False, CHAINED)


def _from_same_boot(capture: CaptureFacts, arrival: Arrival) -> TripTime | None:
    """The NAS time counted back by the board's uptime, None if the board restarted since."""
    if arrival.boot_id != capture.boot_id or arrival.uptime_ms < capture.start_uptime_ms:
        return None
    return TripTime(arrival.now - (arrival.uptime_ms - capture.start_uptime_ms) / 1000, False, SAME_BOOT)


def _from_vehicle_clock(capture: CaptureFacts, arrival: Arrival, calibration: ClockCalibration) -> TripTime | None:
    """The vehicle's minute counter, None without a reading or if the date is absurd."""
    if capture.clock_reading is None:
        return None
    start = calibration.start_of(capture.clock_reading)
    plausible = start >= arrival.now - MAX_AGE_SECONDS and arrival.allows(start)
    return TripTime(start, False, VEHICLE_CLOCK) if plausible else None
