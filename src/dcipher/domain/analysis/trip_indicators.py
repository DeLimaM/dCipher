"""The summary of a trip, or of a part of one."""

from dataclasses import dataclass


@dataclass(frozen=True)
class TripIndicators:
    """Durations in seconds, distances in km, fuel in litres; None when the trip does not say."""

    duration_s: int
    moving_s: int
    running_s: int
    idle_s: int
    cut_s: int
    distance_km: float
    avg_speed_moving: float | None
    fuel_calc_l: float | None
    fuel_source: str | None  # the 66A counter, or the injected quantity
    l100_calc: float | None
    counter_counts: float | None
    trip_km_delta: float | None  # the car's own trip computer
    trip_fuel_delta: float | None
    eco_share: float | None
    eco_known_s: int
    stops: int
    longest_idle_s: int
    clutch_presses: int | None
    clutch_s: int | None
    reverse_count: int | None
