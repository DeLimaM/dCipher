"""How often a signal was recorded."""

from typing import NamedTuple


class SignalRate(NamedTuple):
    """Number of samples of a signal, and samples per second (None for a single instant)."""

    name: str
    samples: int
    rate: float | None
