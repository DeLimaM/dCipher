"""A capture of a finished trip."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Capture:
    """A capture of the trip: its file, and the start and time source it was cut with."""

    path: Path
    start: float
    source: str
