"""A trip closed by silence."""

from dataclasses import dataclass

from .open_trip import OpenTrip


@dataclass(frozen=True)
class SettledTrip:
    """Trip closed for lack of data: if its last capture resumes before the engine end, it continues."""

    trip: OpenTrip
    capture: str
    last_engine: float
    last_ts: float
