"""Where a measure was the lowest or the highest."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Extreme:
    """A value, the trip it comes from, and when: `t` seconds after the start of that trip."""

    value: float
    trip: str
    t: float
