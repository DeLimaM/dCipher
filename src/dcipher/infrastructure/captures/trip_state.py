"""The open trip as a capture starts."""

from dataclasses import dataclass


@dataclass(frozen=True)
class TripState:
    """What is needed to take the trip up again: how it was named and dated, its captures, where the cutting stood."""

    t0: float
    source: str
    approximate: bool
    session: str
    captures: list[str]
    last_engine: float
    last_ts: float
