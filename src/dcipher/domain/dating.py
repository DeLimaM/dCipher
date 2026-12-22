"""Dating: when a recording received from the board really started."""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple, Protocol

from .recording import ClockReading, Trip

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


MAX_AHEAD_SECONDS = 3600.0  # a start in the future: wrong source, not trusted


@dataclass(frozen=True)
class Arrival:
    """The NAS time `now`, and the board's: boot `boot_id`, `uptime_ms` after it (0 and 0 if it did not say)."""

    boot_id: int
    uptime_ms: int
    now: float

    def allows(self, start: float) -> bool:
        """Whether a recording that just arrived can have started at `start`."""
        return start <= self.now + MAX_AHEAD_SECONDS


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


class DatingSource(Protocol):
    """Strategy: one of the ways `TripDater` tries."""

    def date(self, trip: Trip, arrival: Arrival) -> TripTime | None:
        """Start of `trip`, None if this source cannot tell."""


class AnchorDating:
    """The time anchor the board wrote in the recording."""

    @staticmethod
    def date(trip: Trip, arrival: Arrival) -> TripTime | None:
        """The anchored start, unless it is in the future."""
        start = trip.anchored_start
        return TripTime(start, False, ANCHOR) if start is not None and arrival.allows(start) else None


class SameBootDating:
    """The NAS time, counted back by the board's uptime if it has not restarted since the recording."""

    @staticmethod
    def date(trip: Trip, arrival: Arrival) -> TripTime | None:
        """The start counted back, None if the board restarted."""
        if arrival.boot_id != trip.boot_id or arrival.uptime_ms < trip.start_uptime_ms:
            return None
        return TripTime(arrival.now - (arrival.uptime_ms - trip.start_uptime_ms) / 1000, False, SAME_BOOT)


MAX_AGE_SECONDS = 2 * 365 * 86400.0  # counter reset (battery?): the computed date would be absurd


class VehicleClockDating:
    """The vehicle's minute counter, to the nearest minute, once its offset to real time is known."""

    def __init__(self, calibration: ClockCalibration | None) -> None:
        self._calibration = calibration

    def date(self, trip: Trip, arrival: Arrival) -> TripTime | None:
        """The start read on the counter, None without a reading or if the date is absurd."""
        reading = trip.clock_reading
        if self._calibration is None or reading is None:
            return None
        start = self._calibration.start_of(reading)
        if start < arrival.now - MAX_AGE_SECONDS or not arrival.allows(start):
            return None
        return TripTime(start, False, VEHICLE_CLOCK)


class ReceptionDating:
    """Last resort, the reception time: only the duration is reliable."""

    @staticmethod
    def date(trip: Trip, arrival: Arrival) -> TripTime:
        """The start if the recording had just ended when it arrived."""
        return TripTime(arrival.now - trip.duration_s, True, RECEPTION)


class TripDater:
    """Dates a recording on the most reliable source that can tell."""

    def __init__(self, calibration: ClockCalibration | None) -> None:
        self._sources: tuple[DatingSource, ...] = (
            AnchorDating(),
            SameBootDating(),
            VehicleClockDating(calibration),
        )
        self._last_resort = ReceptionDating()

    def date(self, trip: Trip, arrival: Arrival) -> TripTime:
        """Start of `trip`, which just arrived."""
        for source in self._sources:
            if (when := source.date(trip, arrival)) is not None:
                return when
        return self._last_resort.date(trip, arrival)


# Board restarted with the engine running: its next capture starts ~4 s after the last record of the previous one
# (boot, then bus reopened).
CHAIN_GAP_S = 4.0
# Allowed gap between the chained time and the vehicle minute counter: one-minute resolution, plus calibration drift.
# Beyond that, the board stayed off longer than a restart: no chaining.
CHAIN_TOLERANCE_S = 90.0


class CaptureChaining:
    """Places a capture right after the previous one of the archive, when the board restarted in between.

    A board that restarts on the road often sends its capture after another restart, hence without an exact time; to the
    nearest minute, it would overlap or leave a gap with its neighbours, and the trip would be cut.
    """

    def __init__(self, previous_boot: int | None, previous_end: float) -> None:
        self._previous_boot = previous_boot
        self._previous_end = previous_end

    def chain(self, boot_id: int, when: TripTime) -> TripTime:
        """`when`, or the time right after the previous capture if the minute counter, its only source, confirms it."""
        if when.source != VEHICLE_CLOCK or self._previous_boot in (None, boot_id) or not self._previous_end:
            return when
        start = self._previous_end + CHAIN_GAP_S
        if abs(start - when.start) > CHAIN_TOLERANCE_S:
            return when
        return TripTime(start, False, CHAINED)
