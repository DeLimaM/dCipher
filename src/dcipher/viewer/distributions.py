"""Time per band of a measure and engine map: per trip, and added up over all trips."""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Iterator
from typing import Any

from .measures import MEASURE_BY_ID
from .timeseries import TripSeries, ValueBins

ENGINE_RUNNING_RPM = 300.0


RPM_EDGES = (0, 800, 1200, 1600, 2000, 2500, 3000, 4000, 7000)


SPEED_EDGES = (0, 1, 10, 30, 50, 70, 90, 110, 130, 250)


PEDAL_EDGES = (0, 1, 10, 20, 30, 40, 50, 60, 70, 80, 90, 101)


BOOST_BAR_EDGES = (-0.5, 0.05, 0.2, 0.4, 0.6, 0.8, 1, 1.2, 1.5, 3)  # up to 0.05: no boost


SPEED_STEP = 5  # km/h per column of the continuous speed histogram


GG_STEP = 0.02  # g per cell of the g-g cloud


HEAT_RPM_STEP = 250


HEAT_RPM_MAX = 5000


HEAT_Y_BINS = 16


# Over all trips, the engine map's vertical scale is only known at the end: each trip counts its time in fine
# cells, grouped afterwards into whole packs. A fine cell never straddles two cells.
HEAT_MEASURES = ("torque", "load", "boost")


HEAT_FINE_STEP = {"torque": 5.0, "load": 2.0, "boost": 0.05}


HISTOGRAMS = {
    "rpm": ("Time by engine speed", RPM_EDGES),
    "speed": ("Time by speed", SPEED_EDGES),
    "pedal": ("Time by pedal", PEDAL_EDGES),
    "boost": ("Time by boost pressure", BOOST_BAR_EDGES),
}


Column = list[float | None]


class Bands:
    """The time spent per band of one measure of HISTOGRAMS."""

    def __init__(self, measure_id: str) -> None:
        self.measure_id = measure_id
        self.title, self.edges = HISTOGRAMS[measure_id]

    def count(self, column: Column) -> list[int]:
        """Seconds of a 1 Hz column in each band."""
        counts = [0] * (len(self.edges) - 1)
        for value in column:
            if value is not None:
                index = bisect_right(self.edges, value) - 1
                if 0 <= index < len(counts):
                    counts[index] += 1
        return counts

    def _label(self, i: int) -> str:
        top = self.edges[i + 1]
        return f"{self.edges[i]:g}–{min(top, 100) if self.edges[-1] == 101 else top:g}"

    def histogram(self, counts: list[int]) -> dict[str, Any]:
        """The bands with their label and share of the total, and what is needed to display them."""
        measure = MEASURE_BY_ID[self.measure_id]
        total = sum(counts) or 1
        bands = [{"label": self._label(i), "seconds": c, "share": c / total} for i, c in enumerate(counts)]
        return {"title": self.title, "unit": measure["unit"], "type": measure["type"], "bands": bands}


class EngineMap:
    """Seconds per cell of engine speed and of one quantity of HEAT_MEASURES, engine running."""

    COLUMNS = HEAT_RPM_MAX // HEAT_RPM_STEP

    def __init__(self, measure_id: str) -> None:
        self.measure_id = measure_id

    @classmethod
    def of(cls, series: TripSeries) -> EngineMap | None:
        """The map of a trip: torque on the vertical axis, otherwise load, otherwise boost."""
        return next((cls(k) for k in HEAT_MEASURES if series.source_of(MEASURE_BY_ID[k])), None)

    @staticmethod
    def _pairs(rpm: Column, values: Column) -> Iterator[tuple[float, float]]:
        for x, y in zip(rpm, values, strict=False):
            if x is not None and y is not None and x >= ENGINE_RUNNING_RPM:
                yield x, y

    def _column(self, rpm: float) -> int:
        return min(int(rpm // HEAT_RPM_STEP), self.COLUMNS - 1)

    def _payload(self, low: float, step: float, grid: list[list[int]]) -> dict[str, Any]:
        measure = MEASURE_BY_ID[self.measure_id]
        return {
            "x_step": HEAT_RPM_STEP,
            "x_label": "Engine speed (rpm)",
            "y_label": f"{measure['title']} ({measure['unit']})",
            "y_min": low,
            "y_step": step,
            "cells": grid,
            "max": max(max(row) for row in grid),
        }

    def of_trip(self, rpm: Column, values: Column) -> dict[str, Any] | None:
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
        return self._payload(low, step, grid)

    def fine_cells(self, rpm: Column, values: Column) -> dict[tuple[int, int], int]:
        """Seconds per fine cell (engine speed column, row of HEAT_FINE_STEP): adds up from trip to trip."""
        fine_step = HEAT_FINE_STEP[self.measure_id]
        cells: dict[tuple[int, int], int] = {}
        for x, y in self._pairs(rpm, values):
            key = (self._column(x), math.floor(y / fine_step))
            cells[key] = cells.get(key, 0) + 1
        return cells

    def of_cells(self, cells: dict[tuple[int, int], int]) -> dict[str, Any] | None:
        """The map of several trips, from their fine cells added up."""
        if not cells:
            return None
        fine_step = HEAT_FINE_STEP[self.measure_id]
        low = min(row for _, row in cells)
        span = max(row for _, row in cells) + 1 - low
        group = math.ceil(span / HEAT_Y_BINS)
        grid = [[0] * self.COLUMNS for _ in range(math.ceil(span / group))]
        for (column, row), seconds in cells.items():
            grid[(row - low) // group][column] += seconds
        return self._payload(round(low * fine_step, 6), round(group * fine_step, 6), grid)


class SpeedProfile:
    """The continuous speed histogram: seconds per SPEED_STEP km/h, from 0 up to the fastest."""

    @classmethod
    def of_trip(cls, column: Column) -> list[float]:
        """The histogram of a 1 Hz speed column."""
        return cls.of_bins(ValueBins.of([(v, 1.0) for v in column if v is not None], 1.0))

    @staticmethod
    def of_bins(bins: ValueBins) -> list[float]:
        """The histogram of cells added up over several trips."""
        profile: list[float] = []
        for key, seconds in bins.cells.items():
            if key < 0:
                continue
            k = int(key * bins.step // SPEED_STEP)
            profile.extend([0.0] * (k + 1 - len(profile)))
            profile[k] += seconds
        return [round(v, 1) for v in profile]


class GGCloud:
    """The g-g diagram: seconds per cell of GG_STEP g, and the radius that holds 95 % of the time."""

    @staticmethod
    def of(lat: Column, long: Column) -> dict[str, Any] | None:
        """The cloud of two 1 Hz columns, None without any pair."""
        cells: dict[tuple[int, int], int] = {}
        radii = []
        for x, y in zip(lat, long, strict=True):
            if x is None or y is None:
                continue
            key = (round(x / GG_STEP), round(y / GG_STEP))
            cells[key] = cells.get(key, 0) + 1
            radii.append(math.hypot(x, y))
        if not radii:
            return None
        radii.sort()
        return {
            "step": GG_STEP,
            "cells": [[i, j, n] for (i, j), n in sorted(cells.items())],
            "p95": radii[min(int(0.95 * len(radii)), len(radii) - 1)],
        }
