"""Time spent per cell of value."""

from __future__ import annotations

import math
from collections.abc import Iterable

from .held_values import HeldValues
from .measure import Measure

# Over all trips, percentiles are read from an additive histogram: each trip counts its time per cell of this
# width (unit of the measure), the total adds the cells. Precision: half a cell.
# Over all trips, percentiles are read from an additive histogram: each trip counts its time per cell of this
# width (unit of the measure), the total adds the cells. Precision: half a cell.
PERCENTILE_STEP = {
    "speed": 1.0,
    "rpm": 25.0,
    "power": 1.0,
    "torque": 2.0,
    "pedal": 1.0,
    "load": 1.0,
    "brake": 1.0,
    "boost": 0.01,
    "boost_sp": 0.01,
    "rail": 10.0,
    "baro": 0.005,
    "maf": 1.0,
    "fuel_lh": 0.1,
    "fuel_l100": 0.5,
    "fuel_qty": 0.5,
    "coolant": 1.0,
    "intake": 1.0,
    "ambient": 1.0,
    "battery": 0.05,
    "odometer": 1.0,
    "soot": 0.05,
    "lat_g": 0.01,
    "long_g": 0.01,
}


class ValueBins:
    """Time spent per cell of width `step`: the histogram of a measure that adds up from trip to trip."""

    def __init__(self, step: float, cells: dict[int, float] | None = None) -> None:
        self.step = step
        self.cells = {} if cells is None else cells

    @classmethod
    def of(cls, pairs: Iterable[tuple[float, float]], step: float) -> ValueBins:
        """The cells of values and how long each one held."""
        bins = cls(step)
        for value, duration in pairs:
            bins._count(math.floor(value / step + 1e-9), duration)
        return bins

    @staticmethod
    def step_of(measure: Measure) -> float:
        """Width of the cells a measure is counted in: PERCENTILE_STEP, otherwise its last displayed digit."""
        return PERCENTILE_STEP.get(measure.id, 10.0**-measure.digits)

    def add(self, other: ValueBins) -> None:
        """Adds the cells of another trip."""
        for key, seconds in other.cells.items():
            self._count(key, seconds)

    def quantile(self, q: float, low: float, high: float) -> float | None:
        """Percentile approximated from the cell totals: the middle of the cell reached, bounded by the true min and
        max."""
        total = sum(self.cells.values())
        if total <= 0:
            return None
        target, accumulated = q * total, 0.0
        for key in sorted(self.cells):
            accumulated += self.cells[key]
            if accumulated >= target:
                return min(max((key + 0.5) * self.step, low), high)
        return high

    def shape(self, low: float, high: float) -> list[float]:
        """Shape of the distribution between `low` and `high`, each cell taken at its middle."""
        return HeldValues([((key + 0.5) * self.step, d) for key, d in self.cells.items()]).shape(low, high)

    def _count(self, key: int, seconds: float) -> None:
        self.cells[key] = self.cells.get(key, 0.0) + seconds
