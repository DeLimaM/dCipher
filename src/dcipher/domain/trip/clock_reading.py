"""A reading of the vehicle's minute counter."""

from typing import NamedTuple


class ClockReading(NamedTuple):
    """The vehicle counted `minutes`, `ms` after the start of the trip."""

    ms: int
    minutes: int
