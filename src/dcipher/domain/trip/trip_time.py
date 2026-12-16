"""When a trip started."""

from typing import NamedTuple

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
