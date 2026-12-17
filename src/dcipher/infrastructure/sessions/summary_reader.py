"""The summary of a trip, from its database."""

from ...domain.analysis.counter_rate import ML_PER_COUNT, CounterRate
from ...domain.analysis.measure_catalog import VALID_RAW
from ...domain.trip.trip_description import TRIP_MIN_KM
from ...domain.trip.trip_summary import TripSummary
from .trip_database import TripDatabase

COOLANT_UNKNOWN = 215.0  # 0x5DA sends 0xFF at key-on
ECO_NAMES = {frozenset({1.0}): "eco", frozenset({2.0}): "normal"}


class SummaryReader:
    """Sums up a trip without loading its measures."""

    def __init__(self, db: TripDatabase) -> None:
        self._db = db

    def summary(self) -> TripSummary:
        """What the trip list shows."""
        distance, top_speed = self._db.integral("speed_can")
        distance = distance or 0.0
        fuel = self._fuel_l()
        modes = frozenset(value for _, value in self._db.distinct_values(["eco_mode"]))
        return TripSummary(
            distance_km=distance,
            top_speed=top_speed,
            l100=100 * fuel / distance if fuel and distance >= TRIP_MIN_KM else None,
            eco=ECO_NAMES.get(modes, "mixed" if modes else None),
            coolant_start=next((value for value in self._db.values("coolant_can") if value != COOLANT_UNKNOWN), None),
        )

    def changing(self, signals: list[str]) -> list[str]:
        """Those of `signals` that take at least two valid values: the car fills the field."""
        values: dict[str, set[float]] = {}
        for signal, value in self._db.distinct_values(signals):
            if signal not in VALID_RAW or value in VALID_RAW[signal]:
                values.setdefault(signal, set()).add(value)
        return sorted(signal for signal, found in values.items() if len(found) >= 2)

    def _fuel_l(self) -> float | None:
        """Litres used: the 66A counter first, as in the trip's statistics; the injected quantity for trips without
        it."""
        counts = CounterRate.total(list(self._db.values("fuel_counter")))
        return counts * ML_PER_COUNT / 1000 if counts else self._db.integral("fuel_inj_lh")[0]
