"""A decoded value."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Sample:
    """One decoded value of a signal at time `ts`."""

    ts: float
    signal: str
    value: float
