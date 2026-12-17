"""What is needed to recognise a trip in a long list."""

from dataclasses import dataclass


@dataclass(frozen=True)
class TripSummary:
    """Distance, top speed, consumption, driving mode and coolant temperature at the start."""

    distance_km: float
    top_speed: float | None
    l100: float | None
    eco: str | None
    coolant_start: float | None
