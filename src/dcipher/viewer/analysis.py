"""Les calculs sur un trajet : statistiques pondérées, histogrammes, carte moteur, indicateurs, réduction des points."""

from __future__ import annotations

import math
import statistics
from bisect import bisect_right
from collections import deque
from itertools import pairwise
from typing import Any

from .measures import (
    COUNTER_ML_PER_COUNT,
    MEASURE_BY_ID,
    MEASURES,
    source_of,
)

HOLD_CAP_SECONDS = 30.0  # une valeur n'est pas prolongée au-delà : au-delà, on ne sait pas


COUNTER_MODULO = 256


COUNTER_MAX_STEP = 64  # saut plus grand : compteur remis à zéro, pas du carburant


ENGINE_RUNNING_RPM = 300.0


MOVING_KMH = 1.0


CUT_MIN_RPM = 900.0  # coupure d'injection : moteur entraîné au-dessus du ralenti


RPM_EDGES = (0, 800, 1200, 1600, 2000, 2500, 3000, 4000, 7000)


SPEED_EDGES = (0, 1, 10, 30, 50, 70, 90, 110, 130, 250)


PEDAL_EDGES = (0, 1, 10, 20, 30, 40, 50, 60, 70, 80, 90, 101)


BOOST_BAR_EDGES = (-0.5, 0.05, 0.2, 0.4, 0.6, 0.8, 1, 1.2, 1.5, 3)  # jusqu'à 0,05 : pas de suralimentation


HEAT_RPM_STEP = 250


HEAT_RPM_MAX = 5000


HEAT_Y_BINS = 16


PEDAL_CURVE_EDGES = (0, 5, 10, 15, 20, 30, 40, 50, 60, 70, 80, 90, 101)


PEDAL_CURVE_MEASURES = ("torque", "boost", "fuel_lh", "fuel_qty", "maf", "rpm")


MIN_DISTANCE_FOR_L100_KM = 0.2


def measure_rows(
    series: dict[str, tuple[list[float], list[float]]],
    catalog: dict[str, dict[str, Any]],
    changes: frozenset[str],
    start: float,
    end: float,
) -> list[dict[str, Any]]:
    """Statistiques d'une portion, une ligne par mesure, dans l'unité de la mesure."""
    rows = []
    for measure in MEASURES:
        source = source_of(measure, series)
        if source is None or measure.get("state"):
            continue
        name = source["s"]
        stats = weighted_stats(*series[name], start, end, cap_for(name, changes))
        if stats is None:
            continue
        k = source.get("k", 1.0)
        scaled = {key: stats[key] * k for key in ("min", "max", "mean", "stddev", "p05", "median", "p95")}
        rows.append(
            {
                **stats,
                **scaled,
                "id": measure["id"],
                "name": name,
                "label": measure["title"],
                "unit": measure["unit"],
                "type": measure["type"],
                "digits": measure["digits"],
                "status": catalog.get(name, {}).get("status", ""),
            }
        )
    return rows


def on_change_names(catalog: dict[str, dict[str, Any]]) -> frozenset[str]:
    """Trames diffusées : enregistrées à chaque changement, leur valeur reste valable jusqu'au suivant."""
    return frozenset(n for n, entry in catalog.items() if str(entry.get("source", "")).startswith("can:"))


def cap_for(name: str, on_change: frozenset[str]) -> float:
    return math.inf if name in on_change else HOLD_CAP_SECONDS


class CounterRate:
    """Convertit le compteur de carburant (modulo 256, vu aux changements) en comptes/s lissés."""

    WINDOW = 5.0
    EMIT_EVERY = 1.0
    GAP = 2.0  # sans changement depuis ce délai : injection coupée, débit nul

    def __init__(self) -> None:
        self._previous: tuple[float, float] | None = None
        self._steps: deque[tuple[float, float]] = deque()
        self._last_emit = float("-inf")

    def feed(self, ts: float, value: float) -> list[tuple[float, float]]:
        out: list[tuple[float, float]] = []
        if self._previous is None:
            self._previous = (ts, value)
            return out
        last_ts, last_value = self._previous
        self._previous = (ts, value)
        if ts - last_ts > self.GAP:
            out += [(last_ts + 1.0, 0.0), (ts - 0.1, 0.0)]
            self._steps.clear()
        step = (value - last_value) % COUNTER_MODULO
        if step <= COUNTER_MAX_STEP:
            self._steps.append((ts, step))
        while self._steps and ts - self._steps[0][0] > self.WINDOW:
            self._steps.popleft()
        if ts - self._last_emit >= self.EMIT_EVERY:
            out.append((ts, sum(s for _, s in self._steps) / self.WINDOW))
            self._last_emit = ts
        return out


def counter_total(values: list[float]) -> float:
    return sum(step for step in ((b - a) % COUNTER_MODULO for a, b in pairwise(values)) if step <= COUNTER_MAX_STEP)


def weighted_stats(
    ts: list[float], vs: list[float], start: float, end: float, cap: float = HOLD_CAP_SECONDS
) -> dict[str, Any] | None:
    """Statistiques pondérées par le temps : une valeur compte tant qu'elle reste la dernière connue."""
    if not ts or end <= start:
        return None
    first = max(bisect_right(ts, start) - 1, 0)
    pairs: list[tuple[float, float]] = []
    seen: list[float] = []  # min et max couvrent toutes les mesures, même sans poids dans la moyenne
    count = 0
    for i in range(first, len(ts)):
        if ts[i] > end:
            break
        count += ts[i] >= start
        seen.append(vs[i])
        begin = max(ts[i], start)
        stop = min(ts[i + 1] if i + 1 < len(ts) else end, end, ts[i] + cap)
        if stop > begin:
            pairs.append((vs[i], stop - begin))
    if not pairs:
        return None
    total = sum(d for _, d in pairs)
    mean = sum(v * d for v, d in pairs) / total
    variance = sum(d * (v - mean) ** 2 for v, d in pairs) / total
    ordered = sorted(pairs)

    def quantile(q: float) -> float:
        target = q * total
        accumulated = 0.0
        for value, duration in ordered:
            accumulated += duration
            if accumulated >= target:
                return value
        return ordered[-1][0]

    return {
        "count": count,
        "covered_s": round(total, 1),
        "min": min(seen),
        "max": max(seen),
        "mean": mean,
        "stddev": math.sqrt(variance),
        "p05": quantile(0.05),
        "median": quantile(0.5),
        "p95": quantile(0.95),
    }


def hold_column(
    ts: list[float], vs: list[float], start: float, n: int, *, step: float = 1.0, cap: float = HOLD_CAP_SECONDS
) -> list[float | None]:
    """Rééchantillonne en gardant la dernière valeur, sans la prolonger au-delà du plafond."""
    out: list[float | None] = []
    i = 0
    for k in range(n):
        t = start + k * step
        while i < len(ts) and ts[i] <= t:
            i += 1
        out.append(vs[i - 1] if i and t - ts[i - 1] <= cap else None)
    return out


def _edge(value: float) -> str:
    return f"{value:g}"


def bands(column: list[float | None], edges: tuple[float, ...]) -> list[dict[str, Any]]:
    counts = [0] * (len(edges) - 1)
    for value in column:
        if value is not None:
            index = bisect_right(edges, value) - 1
            if 0 <= index < len(counts):
                counts[index] += 1
    total = sum(counts) or 1
    return [
        {
            "label": f"{_edge(edges[i])}–{_edge(min(edges[i + 1], 100) if edges[-1] == 101 else edges[i + 1])}",
            "seconds": c,
            "share": c / total,
        }
        for i, c in enumerate(counts)
    ]


def heatmap(x: list[float | None], y: list[float | None], y_label: str) -> dict[str, Any] | None:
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


def _first_present(series: dict[str, tuple[list[float], list[float]]], *names: str) -> str:
    """Une session en écoute seule n'a pas les PIDs : leur équivalent diffusé prend le relais."""
    return next((name for name in names if name in series), names[0])


def _delta(column: list[float | None]) -> float | None:
    known = [v for v in column if v is not None]
    return known[-1] - known[0] if len(known) >= 2 else None


def compute_kpis(
    series: dict[str, tuple[list[float], list[float]]],
    start: float,
    end: float,
    on_change: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Résumé d'une portion, à partir d'une grille à 1 Hz."""
    n = max(int(end - start), 0)

    def col(name: str) -> list[float | None]:
        return hold_column(*series[name], start, n, cap=cap_for(name, on_change)) if name in series else [None] * n

    speed = col(_first_present(series, "speed", "speed_can"))
    rpm = col(_first_present(series, "rpm", "rpm_can"))
    load, qty, inj, eco = (col(k) for k in ("load", "fuel_qty_mg", "fuel_inj_lh", "eco_mode"))
    moving = sum(1 for v in speed if v is not None and v >= MOVING_KMH)
    distance = sum(v for v in speed if v is not None) / 3600
    running = sum(1 for v in rpm if v is not None and v >= ENGINE_RUNNING_RPM)
    idle = sum(
        1
        for s, r in zip(speed, rpm, strict=False)
        if s is not None and r is not None and s < MOVING_KMH and r >= ENGINE_RUNNING_RPM
    )
    known_inj = [v for v in inj if v is not None]
    fuel_calc = sum(known_inj) / 3600 if known_inj else None

    def in_cut(k: int) -> bool:
        r = rpm[k]
        if r is None or r < CUT_MIN_RPM:
            return False
        if qty[k] is not None:
            return qty[k] <= 0
        return load[k] is not None and load[k] <= 1

    cut = sum(1 for k in range(n) if in_cut(k))
    eco_known = [v for v in eco if v is not None]
    counter_ts, counter_vs = series.get("fuel_counter", ([], []))
    counts = counter_total([v for t, v in zip(counter_ts, counter_vs, strict=False) if start <= t <= end])
    # Une seule valeur de carburant : quantité injectée si lue, sinon compteur 66A (sessions sans lectures DDT).
    fuel_source = "injection" if fuel_calc is not None else None
    if fuel_calc is None and counts:
        fuel_calc = counts * COUNTER_ML_PER_COUNT / 1000
        fuel_source = "counter"
    return {
        "duration_s": n,
        "moving_s": moving,
        "running_s": running,
        "idle_s": idle,
        "cut_s": cut,
        "distance_km": distance,
        "avg_speed_moving": distance / (moving / 3600) if moving else None,
        "fuel_calc_l": fuel_calc,
        "fuel_source": fuel_source,
        "l100_calc": 100 * fuel_calc / distance if fuel_calc and distance >= MIN_DISTANCE_FOR_L100_KM else None,
        "counter_counts": counts if counter_ts else None,
        "trip_km_delta": _delta(col("trip_km")),
        "trip_fuel_delta": _delta(col("trip_fuel_l")),
        "eco_share": sum(1 for v in eco_known if v == 1) / len(eco_known) if eco_known else None,
    }


def pedal_curves(
    series: dict[str, tuple[list[float], list[float]]],
    start: float,
    end: float,
    on_change: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Valeur moyenne de chaque grandeur par tranche de pédale, moteur tournant : effet du mode éco."""
    n = max(int(end - start), 0)
    if "pedal_pct" not in series:
        return {}
    pedal = hold_column(*series["pedal_pct"], start, n, cap=cap_for("pedal_pct", on_change))
    rpm_name = _first_present(series, "rpm", "rpm_can")
    rpm = (
        hold_column(*series[rpm_name], start, n, cap=cap_for(rpm_name, on_change)) if rpm_name in series else [None] * n
    )
    result: dict[str, Any] = {}
    for measure_id in PEDAL_CURVE_MEASURES:
        source = source_of(MEASURE_BY_ID[measure_id], series)
        if source is None:
            continue
        name, k = source["s"], source.get("k", 1.0)
        column = hold_column(*series[name], start, n, cap=cap_for(name, on_change))
        groups: list[list[float]] = [[] for _ in range(len(PEDAL_CURVE_EDGES) - 1)]
        for p, r, v in zip(pedal, rpm, column, strict=False):
            if p is not None and v is not None and r is not None and r >= ENGINE_RUNNING_RPM:
                groups[bisect_right(PEDAL_CURVE_EDGES, p) - 1].append(v * k)
        result[measure_id] = [
            {
                "pedal": (PEDAL_CURVE_EDGES[i] + min(PEDAL_CURVE_EDGES[i + 1], 100)) / 2,
                "mean": statistics.fmean(g) if g else None,
                "seconds": len(g),
            }
            for i, g in enumerate(groups)
        ]
    return result


def downsample(ts: list[float], vs: list[float], limit: int) -> tuple[list[float], list[float]]:
    """Garde le minimum et le maximum de chaque intervalle : les extrêmes restent visibles."""
    if len(ts) <= limit:
        return ts, vs
    size = max(len(ts) * 2 // limit, 2)
    out_t: list[float] = []
    out_v: list[float] = []
    for i in range(0, len(ts), size):
        part = range(i, min(i + size, len(ts)))
        low = min(part, key=lambda k: vs[k])
        high = max(part, key=lambda k: vs[k])
        for k in sorted({low, high}):
            out_t.append(ts[k])
            out_v.append(vs[k])
    return out_t, out_v
