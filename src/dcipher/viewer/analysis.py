"""Les calculs sur un trajet : statistiques pondérées, histogrammes, carte moteur, indicateurs, réduction des points.

Et leur cumul sur tous les trajets : chaque trajet est résumé une fois (`trip_totals`), les résumés s'additionnent
(`merge_totals`) sans relire les mesures.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections import deque
from itertools import pairwise
from typing import Any

from .measures import (
    COUNTER_ML_PER_COUNT,
    MEASURE_BY_ID,
    MEASURES,
    scaled,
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


# Tous trajets confondus, l'échelle verticale de la carte n'est connue qu'à la fin : chaque trajet compte son temps
# dans des cases fines, regroupées ensuite par paquets entiers. Une case fine ne tombe jamais à cheval sur deux cases.
HEAT_MEASURES = ("torque", "load", "boost")


HEAT_FINE_STEP = {"torque": 5.0, "load": 2.0, "boost": 0.05}


HISTOGRAMS = {
    "rpm": ("Time by engine speed", RPM_EDGES),
    "speed": ("Time by speed", SPEED_EDGES),
    "pedal": ("Time by pedal", PEDAL_EDGES),
    "boost": ("Time by boost pressure", BOOST_BAR_EDGES),
}


# Tous trajets confondus, les centiles se lisent sur un histogramme additionnable : chaque trajet compte son temps
# par case de cette largeur (unité de la mesure), le cumul additionne les cases. Précision : une demi-case.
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
        values = {key: scaled(measure, source, stats[key]) for key in ("min", "max", "mean", "p05", "median", "p95")}
        rows.append(
            {
                **stats,
                **values,
                "stddev": stats["stddev"] * source.get("k", 1.0),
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


def weighted_pairs(
    ts: list[float], vs: list[float], start: float, end: float, cap: float = HOLD_CAP_SECONDS
) -> tuple[list[tuple[float, float]], list[int]]:
    """Chaque valeur et sa durée de validité dans [start, end], et les indices des mesures vues."""
    first = max(bisect_right(ts, start) - 1, 0)
    pairs: list[tuple[float, float]] = []
    seen: list[int] = []  # min et max couvrent toutes les mesures, même sans poids dans la moyenne
    for i in range(first, len(ts)):
        if ts[i] > end:
            break
        seen.append(i)
        begin = max(ts[i], start)
        stop = min(ts[i + 1] if i + 1 < len(ts) else end, end, ts[i] + cap)
        if stop > begin:
            pairs.append((vs[i], stop - begin))
    return pairs, seen


def weighted_stats(
    ts: list[float], vs: list[float], start: float, end: float, cap: float = HOLD_CAP_SECONDS
) -> dict[str, Any] | None:
    """Statistiques pondérées par le temps : une valeur compte tant qu'elle reste la dernière connue."""
    if not ts or end <= start:
        return None
    pairs, seen = weighted_pairs(ts, vs, start, end, cap)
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

    low = min(seen, key=vs.__getitem__)
    high = max(seen, key=vs.__getitem__)
    return {
        "count": sum(1 for i in seen if ts[i] >= start),
        "covered_s": round(total, 1),
        "min": vs[low],
        "min_ts": ts[low],
        "max": vs[high],
        "max_ts": ts[high],
        "mean": mean,
        "stddev": math.sqrt(variance),
        "p05": quantile(0.05),
        "median": quantile(0.5),
        "p95": quantile(0.95),
    }


def value_bins(pairs: list[tuple[float, float]], step: float) -> dict[int, float]:
    """Temps passé par case de largeur `step` : l'histogramme additionnable d'une mesure."""
    bins: dict[int, float] = {}
    for value, duration in pairs:
        key = math.floor(value / step + 1e-9)
        bins[key] = bins.get(key, 0.0) + duration
    return bins


def bins_quantile(bins: dict[int, float], step: float, q: float, low: float, high: float) -> float | None:
    """Centile approché par le cumul des cases : le milieu de la case atteinte, borné par le min et le max vrais."""
    total = sum(bins.values())
    if total <= 0:
        return None
    target, accumulated = q * total, 0.0
    for key in sorted(bins):
        accumulated += bins[key]
        if accumulated >= target:
            return min(max((key + 0.5) * step, low), high)
    return high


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


def band_counts(column: list[float | None], edges: tuple[float, ...]) -> list[int]:
    counts = [0] * (len(edges) - 1)
    for value in column:
        if value is not None:
            index = bisect_right(edges, value) - 1
            if 0 <= index < len(counts):
                counts[index] += 1
    return counts


def bands(column: list[float | None], edges: tuple[float, ...]) -> list[dict[str, Any]]:
    return band_list(band_counts(column, edges), edges)


def band_list(counts: list[int], edges: tuple[float, ...]) -> list[dict[str, Any]]:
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
    """Temps passé par bande d'une mesure, avec ce qu'il faut pour l'afficher."""
    title, edges = HISTOGRAMS[measure_id]
    measure = MEASURE_BY_ID[measure_id]
    return {"title": title, "unit": measure["unit"], "type": measure["type"], "bands": band_list(counts, edges)}


def measure_column(
    series: dict[str, tuple[list[float], list[float]]],
    measure_id: str,
    start: float,
    n: int,
    on_change: frozenset[str],
) -> list[float | None]:
    """Une mesure à 1 Hz, dans son unité, depuis la première source présente."""
    source = source_of(MEASURE_BY_ID[measure_id], series)
    if source is None:
        return [None] * n
    measure = MEASURE_BY_ID[measure_id]
    column = hold_column(*series[source["s"]], start, n, cap=cap_for(source["s"], on_change))
    return [None if v is None else scaled(measure, source, v) for v in column]


def heat_measure(series: dict[str, tuple[list[float], list[float]]]) -> str | None:
    """L'axe vertical de la carte moteur : couple, sinon charge, sinon suralimentation."""
    return next((k for k in HEAT_MEASURES if source_of(MEASURE_BY_ID[k], series)), None)


def heat_label(measure_id: str) -> str:
    measure = MEASURE_BY_ID[measure_id]
    return f"{measure['title']} ({measure['unit']})"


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


def heat_cells(x: list[float | None], y: list[float | None], fine_step: float) -> dict[tuple[int, int], int]:
    """Secondes par case fine (colonne de régime, rang de `fine_step`), moteur tournant."""
    columns = HEAT_RPM_MAX // HEAT_RPM_STEP
    cells: dict[tuple[int, int], int] = {}
    for a, b in zip(x, y, strict=False):
        if a is not None and b is not None and a >= ENGINE_RUNNING_RPM:
            key = (min(int(a // HEAT_RPM_STEP), columns - 1), math.floor(b / fine_step))
            cells[key] = cells.get(key, 0) + 1
    return cells


def heat_from_cells(cells: dict[tuple[int, int], int], fine_step: float, y_label: str) -> dict[str, Any] | None:
    """La carte de `heatmap`, à partir des cases fines de plusieurs trajets."""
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
        "eco_known_s": len(eco_known),
    }


SUMMED_KPIS = ("duration_s", "moving_s", "running_s", "idle_s", "cut_s", "distance_km")


def trip_totals(
    series: dict[str, tuple[list[float], list[float]]],
    on_change: frozenset[str],
    start: float,
    end: float,
) -> dict[str, Any]:
    """Ce qui, d'un trajet entier, s'additionne à ceux des autres : indicateurs, temps par bande, carte, moments."""
    n = max(int(end - start), 0)
    columns = {key: measure_column(series, key, start, n, on_change) for key in HISTOGRAMS}
    heat_y = heat_measure(series)
    cells: dict[tuple[int, int], int] = {}
    if heat_y is not None:
        y = columns[heat_y] if heat_y in columns else measure_column(series, heat_y, start, n, on_change)
        cells = heat_cells(columns["rpm"], y, HEAT_FINE_STEP[heat_y])
    moments = {}
    for row in measure_rows(series, {}, on_change, start, end):  # trajet entier : min et max couvrent toute la série
        ts, vs = series[row["name"]]
        low = min(range(len(vs)), key=vs.__getitem__)
        high = max(range(len(vs)), key=vs.__getitem__)
        measure = MEASURE_BY_ID[row["id"]]
        source = next(src for src in measure["sources"] if src["s"] == row["name"])
        pairs, _ = weighted_pairs(ts, vs, start, end, cap_for(row["name"], on_change))
        step = PERCENTILE_STEP.get(row["id"], 10.0 ** -measure["digits"])
        moments[row["id"]] = {
            "source": row["name"],
            "covered_s": row["covered_s"],
            "mean": row["mean"],
            "stddev": row["stddev"],
            "min": scaled(measure, source, vs[low]),
            "min_ts": ts[low],
            "max": scaled(measure, source, vs[high]),
            "max_ts": ts[high],
            "bins": value_bins([(scaled(measure, source, v), d) for v, d in pairs], step),
        }
    return {
        "kpis": compute_kpis(series, start, end, on_change),
        "bands": {key: band_counts(column, HISTOGRAMS[key][1]) for key, column in columns.items()},
        "heat_y": heat_y,
        "heat": cells,
        "measures": moments,
    }


def _merge_moments(table: dict[str, dict[str, Any]], trip_id: str, t0: float, moments: dict[str, Any]) -> None:
    for measure_id, m in moments.items():
        acc = table.setdefault(
            measure_id, {"trips": 0, "covered_s": 0.0, "sum": 0.0, "squares": 0.0, "sources": [], "bins": {}}
        )
        acc["trips"] += 1
        for key, seconds in m["bins"].items():
            acc["bins"][key] = acc["bins"].get(key, 0.0) + seconds
        acc["covered_s"] += m["covered_s"]
        acc["sum"] += m["covered_s"] * m["mean"]
        acc["squares"] += m["covered_s"] * (m["stddev"] ** 2 + m["mean"] ** 2)
        if m["source"] not in acc["sources"]:
            acc["sources"].append(m["source"])
        # Arrondis comme les instants de session_data : la page retrouve exactement l'échantillon de l'extrême.
        if "min" not in acc or m["min"] < acc["min"]:
            acc.update(min=m["min"], min_trip=trip_id, min_t=round(m["min_ts"] - t0, 3))
        if "max" not in acc or m["max"] > acc["max"]:
            acc.update(max=m["max"], max_trip=trip_id, max_t=round(m["max_ts"] - t0, 3))


def merge_totals(trips: list[tuple[dict[str, Any], dict[str, Any]]], statuses: dict[str, str]) -> dict[str, Any]:
    """Tous trajets confondus : sommes, moyennes pondérées par le temps, extrêmes et le trajet où ils ont eu lieu.

    La consommation moyenne ne vaut que pour les trajets dont le carburant est connu : litres et kilomètres de ceux-là.
    """
    sums = dict.fromkeys(SUMMED_KPIS, 0.0)
    fuel_l = fuel_km = eco_s = eco_on = 0.0
    sources: dict[str, int] = {}
    band_sums = {key: [0] * (len(edges) - 1) for key, (_, edges) in HISTOGRAMS.items()}
    band_trips = dict.fromkeys(HISTOGRAMS, 0)
    heat_votes: dict[str, int] = {}
    table: dict[str, dict[str, Any]] = {}
    rows = []
    for info, trip in trips:
        k = trip["kpis"]
        for key in SUMMED_KPIS:
            sums[key] += k[key]
        if k["fuel_calc_l"] is not None:
            fuel_l += k["fuel_calc_l"]
            fuel_km += k["distance_km"]
            sources[k["fuel_source"]] = sources.get(k["fuel_source"], 0) + 1
        if k["eco_share"] is not None:
            eco_s += k["eco_known_s"]
            eco_on += k["eco_share"] * k["eco_known_s"]
        for key, counts in trip["bands"].items():
            band_sums[key] = [a + b for a, b in zip(band_sums[key], counts, strict=True)]
            band_trips[key] += any(counts)
        if trip["heat"]:
            heat_votes[trip["heat_y"]] = heat_votes.get(trip["heat_y"], 0) + 1
        _merge_moments(table, info["id"], info["t0"] or 0.0, trip["measures"])
        rows.append(
            {
                "id": info["id"],
                "started": info["started"],
                "t0": info["t0"],
                **{key: k[key] for key in SUMMED_KPIS},
                "fuel_l": k["fuel_calc_l"],
                "l100": k["l100_calc"],
                "eco_share": k["eco_share"],
                "eco_known_s": k["eco_known_s"],
                "top_speed": trip["measures"].get("speed", {}).get("max"),
            }
        )
    # Une seule grandeur sur l'axe vertical : celle du plus grand nombre de trajets, couple d'abord à égalité.
    heat_y = max(HEAT_MEASURES, key=lambda m: (heat_votes.get(m, 0), -HEAT_MEASURES.index(m)))
    cells: dict[tuple[int, int], int] = {}
    for _, trip in trips:
        if trip["heat_y"] == heat_y:
            for key, seconds in trip["heat"].items():
                cells[key] = cells.get(key, 0) + seconds
    heat = heat_from_cells(cells, HEAT_FINE_STEP[heat_y], heat_label(heat_y))
    if heat is not None:
        heat["trips"] = heat_votes[heat_y]
    measures = []
    for measure in MEASURES:
        acc = table.get(measure["id"])
        if acc is None:
            continue
        covered = acc["covered_s"]
        mean = acc["sum"] / covered if covered else None
        step = PERCENTILE_STEP.get(measure["id"], 10.0 ** -measure["digits"])
        quantiles = {
            key: bins_quantile(acc["bins"], step, q, acc["min"], acc["max"])
            for key, q in (("p05", 0.05), ("median", 0.5), ("p95", 0.95))
        }
        measures.append(
            {
                "id": measure["id"],
                "label": measure["title"],
                "unit": measure["unit"],
                "type": measure["type"],
                "digits": measure["digits"],
                "status": next((statuses[s] for s in acc["sources"] if statuses.get(s)), ""),
                "trips": acc["trips"],
                "covered_s": round(covered, 1),
                "mean": mean,
                "stddev": math.sqrt(max(acc["squares"] / covered - mean**2, 0.0)) if mean is not None else None,
                **quantiles,
                **{key: acc[key] for key in ("min", "min_trip", "min_t", "max", "max_trip", "max_t")},
            }
        )
    distance, moving = sums["distance_km"], sums["moving_s"]
    return {
        "totals": {
            "trips": len(trips),
            **sums,
            "avg_speed_moving": distance / (moving / 3600) if moving else None,
            "fuel_l": fuel_l if sources else None,
            "fuel_km": fuel_km,
            "fuel_sources": sources,
            "l100": 100 * fuel_l / fuel_km if fuel_l and fuel_km >= MIN_DISTANCE_FOR_L100_KM else None,
            "eco_share": eco_on / eco_s if eco_s else None,
        },
        "trips": rows,
        "histograms": {key: {**histogram(key, band_sums[key]), "trips": band_trips[key]} for key in HISTOGRAMS},
        "heatmap": heat,
        "table": measures,
    }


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
