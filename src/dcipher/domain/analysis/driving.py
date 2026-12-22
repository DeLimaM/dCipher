"""How the car was driven: phases, movement, pedals, engine map."""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import groupby, pairwise
from typing import NamedTuple

from .measure_catalog import MEASURE_BY_ID
from .measures import Measure
from .series import Column, Curve, TripSeries
from .statistics import ValueBins


class PhaseRun(NamedTuple):
    """The same phase for `length_s` seconds, from `offset_s` after the start."""

    offset_s: int
    length_s: int
    phase: str


@dataclass(frozen=True)
class HeatMap:
    """Seconds per cell: engine speed across, `measure` upwards from `low`, `step` per row."""

    measure: Measure
    low: float
    step: float
    cells: list[list[int]]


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


MOVING_KMH = 1.0
STOP_MIN_S = 5


class Movement:
    """Speed and engine speed second by second."""

    def __init__(self, speed: Column, rpm: Column) -> None:
        self._speed = speed
        self._rpm = rpm

    def distance_km(self) -> float:
        """Distance covered."""
        return sum(v for v in self._speed if v is not None) / 3600

    def moving_s(self) -> int:
        """Seconds spent moving."""
        return sum(1 for v in self._speed if v is not None and v >= MOVING_KMH)

    def running_s(self) -> int:
        """Seconds with the engine running."""
        return sum(1 for v in self._rpm if v is not None and v >= ENGINE_RUNNING_RPM)

    def idle_s(self) -> int:
        """Seconds standing still with the engine running."""
        return sum(self._idling())

    def longest_idle_s(self) -> int:
        """The longest of these runs of seconds."""
        longest = run = 0
        for idling in self._idling():
            run = run + 1 if idling else 0
            longest = max(longest, run)
        return longest

    def stops(self) -> int:
        """Number of stops after moving.

        A stop lasts at least STOP_MIN_S: shorter dips below MOVING_KMH are creeping in traffic.
        """
        stops = still = 0
        moved = False
        for speed in self._speed:
            if speed is None:
                still = 0
            elif speed >= MOVING_KMH:
                moved, still = True, 0
            else:
                still += 1
                if still == STOP_MIN_S and moved:
                    stops += 1
                    moved = False
        return stops

    def _idling(self) -> Iterator[bool]:
        for speed, rpm in zip(self._speed, self._rpm, strict=True):
            yield speed is not None and rpm is not None and speed < MOVING_KMH and rpm >= ENGINE_RUNNING_RPM


CUT_MIN_RPM = 900.0  # fuel cut-off: engine driven above idle
CUT, MOVING, IDLE, OFF, UNKNOWN = "cut", "moving", "idle", "off", "none"


class TripPhases:
    """One phase per second: the order of the tests is the priority."""

    def __init__(self, speed: Column, rpm: Column, rate: Column, quantity: Column, load: Column) -> None:
        """Columns at 1 Hz: km/h, rpm, then the three ways of seeing a fuel cut-off (counts/s, mg/stroke, %)."""
        self._phases = [
            CUT if self._in_cut(r, *injection) else self._without_cut(s, r)
            for s, r, *injection in zip(speed, rpm, rate, quantity, load, strict=True)
        ]

    def cut_s(self) -> int:
        """Seconds of fuel cut-off."""
        return self._phases.count(CUT)

    def runs(self) -> list[PhaseRun]:
        """Runs of the same phase: the trip bar code."""
        runs = []
        offset = 0
        for phase, seconds in groupby(self._phases):
            length = sum(1 for _ in seconds)
            runs.append(PhaseRun(offset, length, phase))
            offset += length
        return runs

    @staticmethod
    def _without_cut(speed: float | None, rpm: float | None) -> str:
        if speed is not None and speed >= MOVING_KMH:
            return MOVING
        if speed is None or rpm is None:
            return UNKNOWN
        return IDLE if rpm >= ENGINE_RUNNING_RPM else OFF

    @staticmethod
    def _in_cut(rpm: float | None, rate: float | None, quantity: float | None, load: float | None) -> bool:
        """Fuel cut-off: engine driven above idle with nothing injected: the fuel counter still, or else no injected
        quantity (older trips that polled it), or else no load."""
        if rpm is None or rpm < CUT_MIN_RPM:
            return False
        if rate is not None:
            return rate <= 0
        if quantity is not None:
            return quantity <= 0
        return load is not None and load <= 1


# Renault 2-bit switch: 1 = released, 2 = pressed; 0 and 3 (unavailable, invalid) are dropped.
SWITCH_OFF, SWITCH_ON = 1, 2


class SwitchPresses:
    """A switch between two instants; None everywhere without its signal."""

    def __init__(self, series: TripSeries, name: str) -> None:
        self._curve = self._known(series.samples[name]) if name in series.samples else None
        self._cap = series.cap(name)

    def count(self, start: float, end: float) -> int | None:
        """Released-to-pressed transitions.

        An on-change switch is sent only when it moves: its state at the start is the last value before.
        """
        if self._curve is None:
            return None
        kept = [(t, v) for t, v in zip(*self._curve, strict=True) if t <= end]
        first = next((k for k, (t, _) in enumerate(kept) if t >= start), len(kept))
        values = [v for _, v in kept[max(first - 1, 0) :]]
        return sum(1 for a, b in pairwise(values) if a == SWITCH_OFF and b == SWITCH_ON)

    def held_s(self, start: float, seconds: int) -> int | None:
        """Seconds spent pressed."""
        if self._curve is None:
            return None
        held = TripSeries.hold(*self._curve, start, seconds, cap=self._cap)
        return sum(1 for v in held if v == SWITCH_ON)

    @staticmethod
    def _known(curve: Curve) -> Curve:
        """The known states, unavailable and invalid ones aside."""
        kept = [(t, v) for t, v in zip(*curve, strict=True) if v in (SWITCH_OFF, SWITCH_ON)]
        return [t for t, _ in kept], [v for _, v in kept]


SPEED_STEP = 5  # km/h per column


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


GG_STEP = 0.02  # g per cell


@dataclass(frozen=True)
class GGCloud:
    """Seconds per cell of `step` g (`[lateral, longitudinal, seconds]`), and the radius that holds 95 % of the time."""

    step: float
    cells: list[list[int]]
    p95: float

    @classmethod
    def of(cls, lat: Column, long: Column) -> GGCloud | None:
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
        p95 = radii[min(int(0.95 * len(radii)), len(radii) - 1)]
        return cls(GG_STEP, [[i, j, n] for (i, j), n in sorted(cells.items())], p95)


RPM_EDGES = (0, 800, 1200, 1600, 2000, 2500, 3000, 4000, 7000)
SPEED_EDGES = (0, 1, 10, 30, 50, 70, 90, 110, 130, 250)
PEDAL_EDGES = (0, 1, 10, 20, 30, 40, 50, 60, 70, 80, 90, 101)
BOOST_BAR_EDGES = (-0.5, 0.05, 0.2, 0.4, 0.6, 0.8, 1, 1.2, 1.5, 3)  # up to 0.05: no boost
HISTOGRAMS = {
    "rpm": ("Time by engine speed", RPM_EDGES),
    "speed": ("Time by speed", SPEED_EDGES),
    "pedal": ("Time by pedal", PEDAL_EDGES),
    "boost": ("Time by boost pressure", BOOST_BAR_EDGES),
}


class Bands:
    """The bands of one measure of HISTOGRAMS."""

    def __init__(self, measure_id: str) -> None:
        self.measure: Measure = MEASURE_BY_ID[measure_id]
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

    def labels(self) -> list[str]:
        """The text of each band."""
        tops = [min(top, 100) if self.edges[-1] == 101 else top for top in self.edges[1:]]
        return [f"{low:g}–{top:g}" for low, top in zip(self.edges, tops, strict=False)]
