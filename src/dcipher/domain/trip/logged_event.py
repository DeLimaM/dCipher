"""An event as the Diagnostics tab lists it."""

from dataclasses import dataclass


@dataclass(frozen=True)
class LoggedEvent:
    """An event of a trip, `t` seconds after its start."""

    t: float
    kind: str
    detail: str | None
