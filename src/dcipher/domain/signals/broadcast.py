"""A value listened to on the bus."""

from dataclasses import dataclass

from .formula import Formula


@dataclass(frozen=True)
class Broadcast:
    """Value read from a frame broadcast on the bus, without a request."""

    name: str
    label: str
    unit: str
    can_id: int
    nbytes: int
    formula: Formula
    status: str = ""
    min_period: float = 0.0  # seconds between two samples: these frames can arrive at 100 Hz
