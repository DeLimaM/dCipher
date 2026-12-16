"""Captures cut by a restart of the board on the road."""

from ..trip.trip_time import CHAINED, VEHICLE_CLOCK, TripTime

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
