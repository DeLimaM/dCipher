"""A start or an end of a trip."""

from typing import NamedTuple


class Cut(NamedTuple):
    """Start or end of a trip at time `ts`."""

    started: bool  # otherwise: end
    ts: float
