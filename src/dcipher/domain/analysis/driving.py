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
from .series import Column, TripSeries, hold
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
HEAT_COLUMNS = HEAT_RPM_MAX // HEAT_RPM_STEP
HEAT_Y_BINS = 16
# Over all trips, the engine map's vertical scale is only known at the end: each trip counts its time in fine
# cells, grouped afterwards into whole packs. A fine cell never straddles two cells.
HEAT_MEASURES = ("torque", "load", "boost")
HEAT_FINE_STEP = {"torque": 5.0, "load": 2.0, "boost": 0.05}

Cells = dict[tuple[int, int], int]  # seconds per (engine speed column, row)


def heat_measure(series: TripSeries) -> Measure | None:
    """What the engine map of a trip has on its vertical axis: torque, otherwise load, otherwise boost."""
    return next((MEASURE_BY_ID[k] for k in HEAT_MEASURES if series.source_of(MEASURE_BY_ID[k])), None)


def heat_map(measure: Measure, rpm: Column, values: Column) -> HeatMap | None:
    """Seconds per cell of engine speed and of `measure`, engine running; None without any pair.

    The vertical scale is cut to the values met.
    """
    pairs = list(_running_pairs(rpm, values))
    if not pairs:
        return None
    low, high = min(y for _, y in pairs), max(y for _, y in pairs)
    if high <= low:
        high = low + 1
    step = (high - low) / HEAT_Y_BINS
    grid = [[0] * HEAT_COLUMNS for _ in range(HEAT_Y_BINS)]
    for x, y in pairs:
        grid[min(int((y - low) / step), HEAT_Y_BINS - 1)][_heat_column(x)] += 1
    return HeatMap(measure, low, step, grid)


def fine_cells(measure: Measure, rpm: Column, values: Column) -> Cells:
    """Seconds per fine cell (engine speed column, row of HEAT_FINE_STEP): adds up from trip to trip."""
    fine_step = HEAT_FINE_STEP[measure.id]
    cells: Cells = {}
    for x, y in _running_pairs(rpm, values):
        key = (_heat_column(x), math.floor(y / fine_step))
        cells[key] = cells.get(key, 0) + 1
    return cells


def heat_map_of_cells(measure: Measure, cells: Cells) -> HeatMap | None:
    """The map of several trips, from their fine cells added up."""
    if not cells:
        return None
    fine_step = HEAT_FINE_STEP[measure.id]
    low = min(row for _, row in cells)
    span = max(row for _, row in cells) + 1 - low
    group = math.ceil(span / HEAT_Y_BINS)
    grid = [[0] * HEAT_COLUMNS for _ in range(math.ceil(span / group))]
    for (column, row), seconds in cells.items():
        grid[(row - low) // group][column] += seconds
    return HeatMap(measure, round(low * fine_step, 6), round(group * fine_step, 6), grid)


def _running_pairs(rpm: Column, values: Column) -> Iterator[tuple[float, float]]:
    for x, y in zip(rpm, values, strict=False):
        if x is not None and y is not None and x >= ENGINE_RUNNING_RPM:
            yield x, y


def _heat_column(rpm: float) -> int:
    return min(int(rpm // HEAT_RPM_STEP), HEAT_COLUMNS - 1)


MOVING_KMH = 1.0
STOP_MIN_S = 5


def distance_km(speed: Column) -> float:
    """Distance covered at these speeds, one per second."""
    return sum(v for v in speed if v is not None) / 3600


def moving_s(speed: Column) -> int:
    """Seconds spent moving."""
    return sum(1 for v in speed if v is not None and v >= MOVING_KMH)


def running_s(rpm: Column) -> int:
    """Seconds with the engine running."""
    return sum(1 for v in rpm if v is not None and v >= ENGINE_RUNNING_RPM)


def idle_runs(speed: Column, rpm: Column) -> list[int]:
    """Length, in seconds, of each time the car stands still with the engine running."""
    idling = (
        v is not None and r is not None and v < MOVING_KMH and r >= ENGINE_RUNNING_RPM
        for v, r in zip(speed, rpm, strict=True)
    )
    return [sum(1 for _ in seconds) for idle, seconds in groupby(idling) if idle]


def stop_count(speed: Column) -> int:
    """Number of stops after moving.

    A stop lasts at least STOP_MIN_S: shorter dips below MOVING_KMH are creeping in traffic.
    """
    stops = still = 0
    moved = False
    for v in speed:
        if v is None:
            still = 0
        elif v >= MOVING_KMH:
            moved, still = True, 0
        else:
            still += 1
            if still == STOP_MIN_S and moved:
                stops += 1
                moved = False
    return stops


CUT_MIN_RPM = 900.0  # fuel cut-off: engine driven above idle
CUT, MOVING, IDLE, OFF, UNKNOWN = "cut", "moving", "idle", "off", "none"


def trip_phases(speed: Column, rpm: Column, rate: Column, quantity: Column, load: Column) -> list[str]:
    """One phase per second: the order of the tests is the priority.

    Columns at 1 Hz: km/h, rpm, then the three ways of seeing a fuel cut-off (counts/s, mg/stroke, %).
    """
    return [
        CUT if _in_cut(r, *injection) else _phase_without_cut(s, r)
        for s, r, *injection in zip(speed, rpm, rate, quantity, load, strict=True)
    ]


def phase_runs(phases: list[str]) -> list[PhaseRun]:
    """Runs of the same phase: the trip bar code."""
    runs = []
    offset = 0
    for phase, seconds in groupby(phases):
        length = sum(1 for _ in seconds)
        runs.append(PhaseRun(offset, length, phase))
        offset += length
    return runs


def _phase_without_cut(speed: float | None, rpm: float | None) -> str:
    if speed is not None and speed >= MOVING_KMH:
        return MOVING
    if speed is None or rpm is None:
        return UNKNOWN
    return IDLE if rpm >= ENGINE_RUNNING_RPM else OFF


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


def press_count(series: TripSeries, switch: str, start: float, end: float) -> int | None:
    """Released-to-pressed transitions of a switch between two instants, None without its signal.

    An on-change switch is sent only when it moves: its state at the start is the last value before.
    """
    if switch not in series.samples:
        return None
    kept = [(t, v) for t, v in _known_states(series, switch) if t <= end]
    first = next((k for k, (t, _) in enumerate(kept) if t >= start), len(kept))
    values = [v for _, v in kept[max(first - 1, 0) :]]
    return sum(1 for a, b in pairwise(values) if a == SWITCH_OFF and b == SWITCH_ON)


def pressed_s(series: TripSeries, switch: str, start: float, seconds: int) -> int | None:
    """Seconds spent pressed, None without its signal."""
    if switch not in series.samples:
        return None
    states = _known_states(series, switch)
    held = hold([t for t, _ in states], [v for _, v in states], start, seconds, cap=series.cap(switch))
    return sum(1 for v in held if v == SWITCH_ON)


def _known_states(series: TripSeries, switch: str) -> list[tuple[float, float]]:
    """When the switch said released or pressed, unavailable and invalid values aside."""
    return [(t, v) for t, v in zip(*series.samples[switch], strict=True) if v in (SWITCH_OFF, SWITCH_ON)]


SPEED_STEP = 5  # km/h per column


def speed_profile(column: Column) -> list[float]:
    """The histogram of a 1 Hz speed column."""
    return speed_profile_of_bins(ValueBins.of([(v, 1.0) for v in column if v is not None], 1.0))


def speed_profile_of_bins(bins: ValueBins) -> list[float]:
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


# A card shows one bar per band: past 6, the bars run into one another on a short screen. Speed is drawn apart.
RPM_EDGES = (0, 800, 1200, 1600, 2000, 2500, 7000)
SPEED_EDGES = (0, 1, 10, 30, 50, 70, 90, 110, 130, 250)
PEDAL_EDGES = (0, 1, 10, 20, 30, 50, 101)
BOOST_BAR_EDGES = (-0.5, 0.05, 0.2, 0.5, 0.8, 1.2, 3)  # up to 0.05: no boost
HISTOGRAMS = {
    "rpm": ("Time by engine speed", RPM_EDGES),
    "speed": ("Time by speed", SPEED_EDGES),
    "pedal": ("Time by pedal", PEDAL_EDGES),
    "boost": ("Time by boost pressure", BOOST_BAR_EDGES),
}


def band_seconds(measure_id: str, column: Column) -> list[int]:
    """Seconds of a 1 Hz column in each band of this measure of HISTOGRAMS."""
    _, edges = HISTOGRAMS[measure_id]
    counts = [0] * (len(edges) - 1)
    for value in column:
        if value is not None:
            index = bisect_right(edges, value) - 1
            if 0 <= index < len(counts):
                counts[index] += 1
    return counts


def band_labels(measure_id: str) -> list[str]:
    """The text of each band of this measure of HISTOGRAMS."""
    _, edges = HISTOGRAMS[measure_id]
    tops = [min(top, 100) if edges[-1] == 101 else top for top in edges[1:]]
    return [f"{low:g}–{top:g}" for low, top in zip(edges, tops, strict=False)]
