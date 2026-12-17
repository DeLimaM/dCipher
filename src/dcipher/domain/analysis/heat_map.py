"""A map of the time spent."""

from dataclasses import dataclass

from .measure import Measure


@dataclass(frozen=True)
class HeatMap:
    """Seconds per cell: engine speed across, `measure` upwards from `low`, `step` per row."""

    measure: Measure
    low: float
    step: float
    cells: list[list[int]]
