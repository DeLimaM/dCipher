"""A decoded fact that is not a value."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Event:
    """Something other than a value: fault codes, identification, negative or unknown answers, formula errors."""

    ts: float
    kind: str
    detail: str
