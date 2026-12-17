"""Where the engine is used."""

from __future__ import annotations

import math
from collections.abc import Iterator

from .heat_map import HeatMap
from .measure_catalog import MEASURE_BY_ID
from .trip_series import Column, TripSeries

ENGINE_RUNNING_RPM = 300.0
HEAT_RPM_STEP = 250
HEAT_RPM_MAX = 5000
HEAT_Y_BINS = 16
# Over all trips, the engine map's vertical scale is only known at the end: each trip counts its time in fine
# cells, grouped afterwards into whole packs. A fine cell never straddles two cells.
HEAT_MEASURES = ("torque", "load", "boost")
HEAT_FINE_STEP = {"torque": 5.0, "load": 2.0, "boost": 0.05}

Cells = dict[tuple[int, int], int]  # seconds per (engine speed column, row)


class EngineMap:
    """Seconds per cell of engine speed and of one quantity of HEAT_MEASURES, engine running."""

    COLUMNS = HEAT_RPM_MAX // HEAT_RPM_STEP

    def __init__(self, measure_id: str) -> None:
        self.measure = MEASURE_BY_ID[measure_id]

    @classmethod
    def of(cls, series: TripSeries) -> EngineMap | None:
        """The map of a trip: torque on the vertical axis, otherwise load, otherwise boost."""
        return next((cls(k) for k in HEAT_MEASURES if series.source_of(MEASURE_BY_ID[k])), None)

    def of_trip(self, rpm: Column, values: Column) -> HeatMap | None:
        """The map of one trip, its vertical scale cut to the values met; None without any pair."""
        pairs = list(self._pairs(rpm, values))
        if not pairs:
            return None
        low, high = min(y for _, y in pairs), max(y for _, y in pairs)
        if high <= low:
            high = low + 1
        step = (high - low) / HEAT_Y_BINS
        grid = [[0] * self.COLUMNS for _ in range(HEAT_Y_BINS)]
        for x, y in pairs:
            grid[min(int((y - low) / step), HEAT_Y_BINS - 1)][self._column(x)] += 1
        return HeatMap(self.measure, low, step, grid)

    def fine_cells(self, rpm: Column, values: Column) -> Cells:
        """Seconds per fine cell (engine speed column, row of HEAT_FINE_STEP): adds up from trip to trip."""
        fine_step = HEAT_FINE_STEP[self.measure.id]
        cells: Cells = {}
        for x, y in self._pairs(rpm, values):
            key = (self._column(x), math.floor(y / fine_step))
            cells[key] = cells.get(key, 0) + 1
        return cells

    def of_cells(self, cells: Cells) -> HeatMap | None:
        """The map of several trips, from their fine cells added up."""
        if not cells:
            return None
        fine_step = HEAT_FINE_STEP[self.measure.id]
        low = min(row for _, row in cells)
        span = max(row for _, row in cells) + 1 - low
        group = math.ceil(span / HEAT_Y_BINS)
        grid = [[0] * self.COLUMNS for _ in range(math.ceil(span / group))]
        for (column, row), seconds in cells.items():
            grid[(row - low) // group][column] += seconds
        return HeatMap(self.measure, round(low * fine_step, 6), round(group * fine_step, 6), grid)

    @staticmethod
    def _pairs(rpm: Column, values: Column) -> Iterator[tuple[float, float]]:
        for x, y in zip(rpm, values, strict=False):
            if x is not None and y is not None and x >= ENGINE_RUNNING_RPM:
                yield x, y

    def _column(self, rpm: float) -> int:
        return min(int(rpm // HEAT_RPM_STEP), self.COLUMNS - 1)
