"""Time per band of a measure and engine map: per trip, and added up over all trips."""

from __future__ import annotations

import math
from bisect import bisect_right
from typing import Any

from .measures import MEASURE_BY_ID, source_of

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


def _edge(value: float) -> str:
    return f"{value:g}"


def band_counts(column: list[float | None], edges: tuple[float, ...]) -> list[int]:
    """Number of values in each band between `edges`."""
    counts = [0] * (len(edges) - 1)
    for value in column:
        if value is not None:
            index = bisect_right(edges, value) - 1
            if 0 <= index < len(counts):
                counts[index] += 1
    return counts


def band_list(counts: list[int], edges: tuple[float, ...]) -> list[dict[str, Any]]:
    """Bands with their label and share of the total."""
    total = sum(counts) or 1
    return [
        {
            "label": f"{_edge(edges[i])}–{_edge(min(edges[i + 1], 100) if edges[-1] == 101 else edges[i + 1])}",
            "seconds": c,
            "share": c / total,
        }
        for i, c in enumerate(counts)
    ]


def histogram(measure_id: str, counts: list[int]) -> dict[str, Any]:
    """Time spent per band of a measure, with what is needed to display it."""
    title, edges = HISTOGRAMS[measure_id]
    measure = MEASURE_BY_ID[measure_id]
    return {"title": title, "unit": measure["unit"], "type": measure["type"], "bands": band_list(counts, edges)}


def heat_measure(series: dict[str, tuple[list[float], list[float]]]) -> str | None:
    """The engine map's vertical axis: torque, otherwise load, otherwise boost."""
    return next((k for k in HEAT_MEASURES if source_of(MEASURE_BY_ID[k], series)), None)


def heat_label(measure_id: str) -> str:
    """Axis label of a measure: title and unit."""
    measure = MEASURE_BY_ID[measure_id]
    return f"{measure['title']} ({measure['unit']})"


def heatmap(x: list[float | None], y: list[float | None], y_label: str) -> dict[str, Any] | None:
    """Engine map: `y` against engine speed, engine running only; None without any pair."""
    pairs = [(a, b) for a, b in zip(x, y, strict=False) if a is not None and b is not None and a >= ENGINE_RUNNING_RPM]
    if not pairs:
        return None
    low, high = min(b for _, b in pairs), max(b for _, b in pairs)
    if high <= low:
        high = low + 1
    step = (high - low) / HEAT_Y_BINS
    columns = HEAT_RPM_MAX // HEAT_RPM_STEP
    cells = [[0] * columns for _ in range(HEAT_Y_BINS)]
    for a, b in pairs:
        cx = min(int(a // HEAT_RPM_STEP), columns - 1)
        cy = min(int((b - low) / step), HEAT_Y_BINS - 1)
        cells[cy][cx] += 1
    return {
        "x_step": HEAT_RPM_STEP,
        "x_label": "Engine speed (rpm)",
        "y_label": y_label,
        "y_min": low,
        "y_step": step,
        "cells": cells,
        "max": max(max(row) for row in cells),
    }


def heat_cells(x: list[float | None], y: list[float | None], fine_step: float) -> dict[tuple[int, int], int]:
    """Seconds per fine cell (engine speed column, `fine_step` row), engine running."""
    columns = HEAT_RPM_MAX // HEAT_RPM_STEP
    cells: dict[tuple[int, int], int] = {}
    for a, b in zip(x, y, strict=False):
        if a is not None and b is not None and a >= ENGINE_RUNNING_RPM:
            key = (min(int(a // HEAT_RPM_STEP), columns - 1), math.floor(b / fine_step))
            cells[key] = cells.get(key, 0) + 1
    return cells


def heat_from_cells(cells: dict[tuple[int, int], int], fine_step: float, y_label: str) -> dict[str, Any] | None:
    """The `heatmap` map, from the fine cells of several trips."""
    if not cells:
        return None
    low = min(row for _, row in cells)
    span = max(row for _, row in cells) + 1 - low
    group = math.ceil(span / HEAT_Y_BINS)
    grid = [[0] * (HEAT_RPM_MAX // HEAT_RPM_STEP) for _ in range(math.ceil(span / group))]
    for (column, row), seconds in cells.items():
        grid[(row - low) // group][column] += seconds
    return {
        "x_step": HEAT_RPM_STEP,
        "x_label": "Engine speed (rpm)",
        "y_label": y_label,
        "y_min": round(low * fine_step, 6),
        "y_step": round(group * fine_step, 6),
        "cells": grid,
        "max": max(max(row) for row in grid),
    }


def speed_profile(column: list[float | None]) -> list[float]:
    """Seconds per `SPEED_STEP` km/h, from 0 up to the fastest: the continuous speed histogram of a trip."""
    counts: dict[int, float] = {}
    for v in column:
        if v is not None:
            counts[math.floor(v)] = counts.get(math.floor(v), 0.0) + 1.0
    return profile_from_bins(counts, 1.0)


def profile_from_bins(bins: dict[int, float], step: float) -> list[float]:
    """Cells of width `step` regrouped per `SPEED_STEP`: the speed histogram over all trips."""
    profile: list[float] = []
    for key, seconds in bins.items():
        if key < 0:
            continue
        k = int(key * step // SPEED_STEP)
        profile.extend([0.0] * (k + 1 - len(profile)))
        profile[k] += seconds
    return [round(v, 1) for v in profile]


def gg_cloud(lat: list[float | None], long: list[float | None]) -> dict[str, Any] | None:
    """g-g diagram: seconds per cell of `GG_STEP` g, and the radius that holds 95 % of the time."""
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
