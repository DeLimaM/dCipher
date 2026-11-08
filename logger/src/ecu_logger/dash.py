"""Tableau de bord local : direct, rejeu, statistiques et comparaison de sessions.

Lecture seule : ce module n'ouvre jamais le bus et n'importe rien de l'émission. Le
direct suit la base SQLite qu'écrit `dcipher record` (mode WAL, validée chaque seconde).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import re
import sqlite3
import statistics
import threading
import time
from bisect import bisect_right
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import pairwise
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from .boardstatus import read_status, summarize
from .definitions import Definitions
from .videojobs import VideoBusy, VideoError, VideoService, parse_options

STATIC_DIR = Path(__file__).resolve().parent / "dash_static"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/uPlot.iife.min.js": ("uPlot.iife.min.js", "text/javascript; charset=utf-8"),
    "/uPlot.min.css": ("uPlot.min.css", "text/css; charset=utf-8"),
    "/video.js": ("video.js", "text/javascript; charset=utf-8"),
    "/board.js": ("board.js", "text/javascript; charset=utf-8"),
}
# Cheval-vapeur métrique (735,5 W), celui de la fiche du moteur : 66 kW = 90. Le hp anglo-saxon (745,7 W) donnerait 88.
KW_TO_METRIC_HP = 1.35962
MAX_VIDEO_REQUEST_BYTES = 4096
VIDEO_CHUNK_BYTES = 1 << 20
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}

LIVE_STALE_SECONDS = 20.0  # sans écriture depuis ce délai : session interrompue, pas en direct
HOLD_CAP_SECONDS = 30.0  # une valeur n'est pas prolongée au-delà : au-delà, on ne sait pas
MAX_POINTS_PER_SIGNAL = 20000
MAX_CACHED_RESPONSE_BYTES = 128_000_000
MAX_CACHED_SERIES = 4  # trajets gardés en mémoire pour les statistiques d'une portion
GZIP_MIN_BYTES = 1024
GZIP_LEVEL_STORED = 6  # compressé une seule fois, puis resservi
GZIP_LEVEL_ON_THE_FLY = 1  # recalculé à chaque requête
JSON_TYPE = "application/json; charset=utf-8"
COUNTER_MODULO = 256
COUNTER_MAX_STEP = 64  # saut plus grand : compteur remis à zéro, pas du carburant
RATE_SIGNAL = "fuel_rate_cps"
COUNTER_ML_PER_COUNT = 0.081  # 66A, mesuré sur les tics de trip_fuel_l (signaux.md)
COUNTER_LH_PER_CPS = COUNTER_ML_PER_COUNT * 3.6
RATE_LABEL = {"name": RATE_SIGNAL, "label": "Fuel counter rate", "unit": "counts/s", "source": "computed"}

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

# Une grandeur physique = une mesure, une unité, une couleur (son type). Les sources sont essayées dans l'ordre : la
# première présente dans la session donne la valeur. Tout le reste (témoins, doublons) ne se voit qu'en diagnostic.
MEASURES: tuple[dict[str, Any], ...] = (
    {
        "id": "speed",
        "title": "Speed",
        "type": "speed",
        "unit": "km/h",
        "digits": 0,
        "sources": [{"s": "speed"}, {"s": "speed_can"}],
    },
    {
        "id": "rpm",
        "title": "Engine speed",
        "type": "rpm",
        "unit": "rpm",
        "digits": 0,
        "sources": [{"s": "rpm"}, {"s": "rpm_can"}],
    },
    {"id": "pedal", "title": "Pedal", "type": "pedal", "unit": "%", "digits": 0, "sources": [{"s": "pedal_pct"}]},
    {"id": "load", "title": "Load", "type": "pedal", "unit": "%", "digits": 0, "sources": [{"s": "load"}]},
    {
        "id": "torque",
        "title": "Torque",
        "type": "torque",
        "unit": "Nm",
        "digits": 0,
        "sources": [{"s": "torque_nm"}, {"s": "torque_can"}],
    },
    {
        "id": "power",
        "title": "Power",
        "type": "torque",
        "unit": "hp",
        "digits": 0,
        "sources": [{"s": "power_kw", "k": KW_TO_METRIC_HP}],
    },
    {
        "id": "boost",
        "title": "Boost pressure",
        "short": "Boost",
        "type": "pressure",
        "unit": "bar",
        "digits": 2,
        "sources": [{"s": "boost_rel_bar"}, {"s": "boost_kpa", "k": 0.01}],
    },
    {
        "id": "boost_sp",
        "title": "Boost target",
        "short": "Target",
        "type": "pressure",
        "unit": "bar",
        "digits": 2,
        "sources": [{"s": "boost_sp_rel_bar"}],
    },
    {
        "id": "rail",
        "title": "Rail pressure",
        "short": "Rail",
        "type": "pressure",
        "unit": "bar",
        "digits": 0,
        "sources": [{"s": "rail_kpa", "k": 0.01}],
    },
    {
        "id": "baro",
        "title": "Barometric pressure",
        "type": "pressure",
        "unit": "bar",
        "digits": 2,
        "sources": [{"s": "baro_kpa", "k": 0.01}],
    },
    {
        "id": "fuel_lh",
        "title": "Fuel flow",
        "short": "Fuel flow",
        "type": "fuel",
        "unit": "L/h",
        "digits": 1,
        "sources": [{"s": "fuel_inj_lh"}, {"s": RATE_SIGNAL, "k": COUNTER_LH_PER_CPS}, {"s": "fuel_rate"}],
    },
    {
        "id": "fuel_l100",
        "title": "Instant consumption",
        "short": "Consumption",
        "type": "fuel",
        "unit": "L/100 km",
        "digits": 1,
        "sources": [{"s": "fuel_inj_l100"}, {"s": "fuel_l100"}],
    },
    {
        "id": "fuel_qty",
        "title": "Injected fuel",
        "type": "fuel",
        "unit": "mg/stroke",
        "digits": 1,
        "sources": [{"s": "fuel_qty_mg"}],
    },
    {
        "id": "coolant",
        "title": "Coolant",
        "type": "temperature",
        "unit": "°C",
        "digits": 0,
        "warn": 105,
        "crit": 115,
        "sources": [{"s": "coolant"}, {"s": "coolant_can"}],
    },
    {
        "id": "oil",
        "title": "Oil",
        "type": "temperature",
        "unit": "°C",
        "digits": 0,
        "warn": 125,
        "crit": 140,
        "sources": [{"s": "oil_pid"}],
    },
    {
        "id": "intake",
        "title": "Intake air",
        "type": "temperature",
        "unit": "°C",
        "digits": 0,
        "sources": [{"s": "intake_temp"}],
    },
    {
        "id": "ambient",
        "title": "Ambient",
        "type": "temperature",
        "unit": "°C",
        "digits": 0,
        "sources": [{"s": "ambient_temp"}, {"s": "ambient_can"}],
    },
    {"id": "maf", "title": "Air flow", "type": "other", "unit": "g/s", "digits": 1, "sources": [{"s": "maf"}]},
    {"id": "odometer", "title": "Odometer", "type": "other", "unit": "km", "digits": 1, "sources": [{"s": "odometer"}]},
    {
        "id": "battery",
        "title": "Battery",
        "type": "other",
        "unit": "V",
        "digits": 1,
        "low": 11.8,
        "sources": [{"s": "battery"}],
    },
    {"id": "soot", "title": "DPF soot", "type": "other", "unit": "g", "digits": 2, "sources": [{"s": "soot_g"}]},
    {
        "id": "eco",
        "title": "Mode",
        "type": "other",
        "unit": "",
        "digits": 0,
        "state": True,
        "sources": [{"s": "eco_mode"}],
    },
)
MEASURE_BY_ID = {m["id"]: m for m in MEASURES}


def _panel(panel: dict[str, Any]) -> dict[str, Any]:
    first = MEASURE_BY_ID[panel["series"][0]["m"]]
    return {**panel, "unit": first["unit"], "type": first["type"]}


# Un panneau = une seule unité, un seul type de mesure donc une seule couleur, et au plus 4 courbes.
PANELS: tuple[dict[str, Any], ...] = tuple(
    _panel(p)
    for p in (
        {"id": "speed", "title": "Speed", "series": [{"m": "speed"}]},
        {"id": "rpm", "title": "Engine speed", "series": [{"m": "rpm"}]},
        {"id": "pedal", "title": "Pedal and load", "series": [{"m": "pedal"}, {"m": "load"}]},
        {"id": "torque", "title": "Torque", "series": [{"m": "torque"}]},
        {"id": "power", "title": "Power", "series": [{"m": "power"}]},
        {
            "id": "boost",
            "title": "Boost pressure",
            "series": [{"m": "boost", "n": "Measured"}, {"m": "boost_sp", "n": "Target"}],
        },
        {"id": "rail", "title": "Rail pressure", "series": [{"m": "rail"}]},
        {"id": "fuel_flow", "title": "Fuel flow", "series": [{"m": "fuel_lh"}]},
        {"id": "consumption", "title": "Instant consumption", "ymax": 40, "series": [{"m": "fuel_l100"}]},
        {"id": "fuel_qty", "title": "Injected fuel", "series": [{"m": "fuel_qty"}]},
        {
            "id": "temperatures",
            "title": "Temperatures",
            "series": [{"m": "coolant"}, {"m": "oil"}, {"m": "intake"}, {"m": "ambient"}],
        },
        {"id": "air", "title": "Air flow", "series": [{"m": "maf"}]},
        {"id": "battery", "title": "Battery", "series": [{"m": "battery"}]},
        {"id": "soot", "title": "DPF soot", "series": [{"m": "soot"}]},
        {"id": "eco", "title": "Mode", "step": True, "states": {"1": "Eco", "2": "Normal"}, "series": [{"m": "eco"}]},
    )
)
COCKPIT = ("speed", "rpm", "pedal", "boost", "torque", "power")  # la vidéo n'en garde que les 4 premiers
TILES = (
    "speed",
    "rpm",
    "pedal",
    "torque",
    "power",
    "boost",
    "rail",
    "coolant",
    "oil",
    "battery",
    "fuel_lh",
    "fuel_l100",
    "soot",
    "odometer",
)
# Signaux enregistrés mais visibles seulement en diagnostic : doublons, témoins, valeurs constantes ou réfutées.
DIAGNOSTIC_ONLY = frozenset(
    {
        "boost_mbar",
        "boost_sp_hpa",
        "fuel_counter",
        "fuel_level",
        "map_kpa",
        "map_max_kpa",
        "map_mbar",
        "oil_temp",
        "pedal",
        "regen_ok",
        "rpm_ddt",
        "trip_fuel_l",
        "trip_km",
        "trip_l100",
        "vehicle_minutes",
    }
)
TRIP_MIN_KM = 0.2  # en dessous : essai à l'arrêt ou manœuvre, pas un trajet


def source_of(measure: dict[str, Any], series: dict[str, tuple[list[float], list[float]]]) -> dict[str, Any] | None:
    """La source qui donne la valeur de cette mesure dans cette session : la première présente."""
    return next((src for src in measure["sources"] if src["s"] in series and series[src["s"]][0]), None)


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


# ------------------------------------------------------------------ calculs ----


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


# ----------------------------------------------------------------- sessions ----


def open_readonly(path: Path) -> sqlite3.Connection:
    # Montage en lecture seule (NAS) : SQLite ne peut y poser ni verrou ni fichier -shm, et rien n'y change.
    immutable = "" if os.access(path.parent, os.W_OK) else "&immutable=1"
    return sqlite3.connect(
        f"file:{quote(str(path))}?mode=ro{immutable}", uri=True, timeout=2.0, check_same_thread=False
    )


def parse_iso(text: str | None) -> float | None:
    return datetime.fromisoformat(text).timestamp() if text else None


def _integral(db: sqlite3.Connection, signal: str) -> tuple[float | None, float | None]:
    """Intégrale sur le temps (valeur × heures, chaque valeur tenue 30 s au plus) et maximum d'un signal."""
    return db.execute(
        "SELECT SUM(v * dt) / 3600, MAX(v) FROM (SELECT value AS v, "
        "MIN(LEAD(ts) OVER (ORDER BY ts) - ts, ?) AS dt FROM sample WHERE signal = ?)",
        (HOLD_CAP_SECONDS, signal),
    ).fetchone()


def _trip_summary(db: sqlite3.Connection) -> dict[str, Any]:
    """Ce qu'il faut pour reconnaître un trajet dans une longue liste, sans charger ses mesures."""
    distance, top_speed = _integral(db, "speed")
    if distance is None:
        distance, top_speed = _integral(db, "speed_can")
    fuel, _ = _integral(db, "fuel_inj_lh")
    distance = distance or 0.0
    modes = {row[0] for row in db.execute("SELECT DISTINCT value FROM sample WHERE signal = 'eco_mode'")}
    first = db.execute(
        "SELECT value FROM sample WHERE signal IN ('coolant', 'coolant_can') ORDER BY ts LIMIT 1"
    ).fetchone()
    return {
        "distance_km": distance,
        "top_speed": top_speed,
        "l100": 100 * fuel / distance if fuel and distance >= TRIP_MIN_KM else None,
        "eco": {frozenset({1.0}): "eco", frozenset({2.0}): "normal"}.get(frozenset(modes), "mixed" if modes else None),
        "coolant_start": first[0] if first else None,
    }


@dataclass(frozen=True)
class Payload:
    """Une réponse prête à envoyer : le corps, sa version compressée s'il en vaut la peine, son empreinte."""

    body: bytes
    gz: bytes | None
    etag: str

    @property
    def size(self) -> int:
        return len(self.body) + len(self.gz or b"")


def make_payload(body: bytes, level: int | None) -> Payload:
    gz = gzip.compress(body, level, mtime=0) if level is not None and len(body) >= GZIP_MIN_BYTES else None
    return Payload(body, gz, hashlib.blake2b(body, digest_size=12).hexdigest())


class ResponseCache:
    """Réponses déjà calculées, les moins récemment servies retirées d'abord.

    Un trajet terminé ne change plus : le recalculer à chaque ouverture coûtait 300 ms sur le NAS. Les clés contiennent
    la version du fichier, un trajet recalculé (`redecode --overwrite`) n'y retrouve donc jamais son ancienne réponse.
    """

    def __init__(self, max_bytes: int = MAX_CACHED_RESPONSE_BYTES) -> None:
        self.max_bytes = max_bytes
        self.size = 0
        self._entries: OrderedDict[tuple[Any, ...], Payload] = OrderedDict()
        self._lock = threading.Lock()

    def fetch(self, key: tuple[Any, ...], compute: Callable[[], bytes]) -> Payload:
        with self._lock:
            found = self._entries.get(key)
            if found is not None:
                self._entries.move_to_end(key)
                return found
        payload = make_payload(compute(), GZIP_LEVEL_STORED)  # hors du verrou : les autres requêtes ne l'attendent pas
        with self._lock:
            previous = self._entries.pop(key, None)
            self.size -= previous.size if previous else 0
            self._entries[key] = payload
            self.size += payload.size
            while self.size > self.max_bytes:
                _, oldest = self._entries.popitem(last=False)
                self.size -= oldest.size
        return payload


@dataclass
class SessionStore:
    root: Path
    defs: Definitions | None = None
    _cache: dict[Path, tuple[tuple[float, int], dict[str, Any]]] = field(default_factory=dict)
    _series: OrderedDict[tuple[str, str], dict[str, tuple[list[float], list[float]]]] = field(
        default_factory=OrderedDict
    )
    _series_lock: threading.Lock = field(default_factory=threading.Lock)

    def _describe(self, path: Path) -> dict[str, Any] | None:
        stat = path.stat()
        wal = path.with_name(path.name + "-wal")
        wal_stat = wal.stat() if wal.exists() else None
        written = max(stat.st_mtime, wal_stat.st_mtime if wal_stat else 0.0)
        key = (
            stat.st_mtime,
            stat.st_size + (wal_stat.st_size if wal_stat else 0),
        )  # lire une base touche la date du WAL
        cached = self._cache.get(path)
        if cached is not None and cached[0] == key and not cached[1]["live"]:
            return cached[1]
        try:
            with open_readonly(path) as db:
                row = db.execute(
                    "SELECT started_utc, ended_utc, iface, mode, vin, defs_version, raw_file FROM session"
                ).fetchone()
                samples, first, last = db.execute("SELECT COUNT(*), MIN(ts), MAX(ts) FROM sample").fetchone()
                events = db.execute("SELECT COUNT(*) FROM event").fetchone()[0]
                summary = _trip_summary(db)
        except sqlite3.Error:
            return None
        if row is None:
            return None
        ended = row[1]
        info = {
            "id": path.name.split(".", 1)[0],
            "file": path.name,
            "stamp": f"{key[0]}-{key[1]}",  # change si le fichier change : identifie cette version du trajet
            "redecoded": ".redecode." in path.name,
            "started": row[0],
            "ended": ended,
            "iface": row[2],
            "mode": row[3],
            "vin": row[4],
            "defs_version": row[5],
            "samples": samples,
            "events": events,
            "t0": first if first is not None else parse_iso(row[0]),
            "t1": last if last is not None else parse_iso(row[0]),
            "live": not ended and time.time() - written <= LIVE_STALE_SECONDS,
            "interrupted": not ended and time.time() - written > LIVE_STALE_SECONDS,
            **summary,
            "kind": "trip" if summary["distance_km"] >= TRIP_MIN_KM else "stopped" if samples else "empty",
        }
        info["duration_s"] = max((info["t1"] or 0) - (info["t0"] or 0), 0)
        raw = path.with_name(f"{info['id']}.log")
        info["raw_path"] = str(raw) if raw.exists() else None
        info["stale_defs"] = bool(self.defs and row[5] != self.defs.version)
        self._cache[path] = (key, info)
        return info

    def list_sessions(self) -> list[dict[str, Any]]:
        by_id: dict[str, list[dict[str, Any]]] = {}
        if not self.root.is_dir():
            return []
        for path in sorted(self.root.glob("*.sqlite")):
            info = self._describe(path)
            if info is not None:
                by_id.setdefault(info["id"], []).append(info)
        chosen = []
        for versions in by_id.values():
            live = [v for v in versions if v["live"]]
            redecoded = [v for v in versions if v["redecoded"]]
            chosen.append(live[0] if live else redecoded[0] if redecoded else versions[0])
        return sorted(chosen, key=lambda s: s["started"] or "", reverse=True)

    def find(self, session_id: str) -> dict[str, Any] | None:
        return next((s for s in self.list_sessions() if s["id"] == session_id), None)

    def path_of(self, info: dict[str, Any]) -> Path:
        return self.root / info["file"]

    def signal_catalog(self, db: sqlite3.Connection) -> dict[str, dict[str, Any]]:
        # Libellé et unité des définitions actuelles : les anciennes sessions gardent ceux de leur enregistrement.
        known = {x.name: x for x in (*self.defs.signals, *self.defs.derived, *self.defs.broadcast)} if self.defs else {}
        catalog = {
            name: {
                "name": name,
                "label": known[name].label if name in known else label or name,
                "unit": known[name].unit if name in known else unit or "",
                "source": source or "",
            }
            for name, label, unit, source in db.execute("SELECT name, label, unit, source FROM signal")
        }
        catalog[RATE_SIGNAL] = dict(RATE_LABEL)
        statuses = self.defs.statuses() if self.defs else {}
        for name, entry in catalog.items():
            entry["status"] = statuses.get(name, "")
        return catalog

    def load_series(self, info: dict[str, Any]) -> dict[str, tuple[list[float], list[float]]]:
        """Les mesures d'un trajet. Partagées entre requêtes une fois le trajet terminé : à ne pas modifier."""
        if info["live"]:
            return self._read_series(info)
        key = (info["file"], info["stamp"])
        with self._series_lock:
            found = self._series.get(key)
            if found is not None:
                self._series.move_to_end(key)
                return found
        series = self._read_series(info)
        with self._series_lock:
            self._series[key] = series
            while len(self._series) > MAX_CACHED_SERIES:
                self._series.popitem(last=False)
        return series

    def _read_series(self, info: dict[str, Any]) -> dict[str, tuple[list[float], list[float]]]:
        series: dict[str, tuple[list[float], list[float]]] = {}
        with open_readonly(self.path_of(info)) as db:
            for name, ts, value in db.execute("SELECT signal, ts, value FROM sample ORDER BY ts"):
                entry = series.get(name)
                if entry is None:
                    entry = series[name] = ([], [])
                entry[0].append(ts)
                entry[1].append(value)
        if "fuel_counter" in series:
            rate = CounterRate()
            out_t: list[float] = []
            out_v: list[float] = []
            for ts, value in zip(*series["fuel_counter"], strict=True):
                for t, v in rate.feed(ts, value):
                    out_t.append(t)
                    out_v.append(v)
            if out_t:
                series[RATE_SIGNAL] = (out_t, out_v)
        return series

    def session_data(self, info: dict[str, Any], limit: int = MAX_POINTS_PER_SIGNAL) -> dict[str, Any]:
        series = self.load_series(info)
        with open_readonly(self.path_of(info)) as db:
            catalog = self.signal_catalog(db)
            last_rowid = db.execute("SELECT COALESCE(MAX(rowid), 0) FROM sample").fetchone()[0]
        t0 = info["t0"] or 0.0
        payload = {}
        for name, (ts, vs) in series.items():
            small_t, small_v = downsample(ts, vs, limit)
            payload[name] = {"t": [round(t - t0, 3) for t in small_t], "v": [round(v, 4) for v in small_v]}
        return {"session": info, "t0": t0, "signals": payload, "catalog": catalog, "last_rowid": last_rowid}

    def range_of(self, info: dict[str, Any], query: dict[str, list[str]]) -> tuple[float, float]:
        t0, t1 = info["t0"] or 0.0, info["t1"] or 0.0
        start = t0 + _number(query, "from", 0.0)
        end = t0 + _number(query, "to", t1 - t0)
        return max(start, t0), min(max(end, start), t1)

    def session_stats(self, info: dict[str, Any], start: float, end: float) -> dict[str, Any]:
        series = self.load_series(info)
        with open_readonly(self.path_of(info)) as db:
            catalog = self.signal_catalog(db)
        changes = on_change_names(catalog)
        n = max(int(end - start), 0)

        def col(measure_id: str) -> list[float | None]:
            source = source_of(MEASURE_BY_ID[measure_id], series)
            if source is None:
                return [None] * n
            k = source.get("k", 1.0)
            column = hold_column(*series[source["s"]], start, n, cap=cap_for(source["s"], changes))
            return [None if v is None else v * k for v in column]

        heat_y = next((k for k in ("torque", "load", "boost") if source_of(MEASURE_BY_ID[k], series)), None)
        histograms = {
            "rpm": {
                "title": "Time by engine speed",
                "unit": "rpm",
                "type": "rpm",
                "bands": bands(col("rpm"), RPM_EDGES),
            },
            "speed": {
                "title": "Time by speed",
                "unit": "km/h",
                "type": "speed",
                "bands": bands(col("speed"), SPEED_EDGES),
            },
            "pedal": {
                "title": "Time by pedal",
                "unit": "%",
                "type": "pedal",
                "bands": bands(col("pedal"), PEDAL_EDGES),
            },
            "boost": {
                "title": "Time by boost pressure",
                "unit": "bar",
                "type": "pressure",
                "bands": bands(col("boost"), BOOST_BAR_EDGES),
            },
        }
        heat = None
        if heat_y:
            measure = MEASURE_BY_ID[heat_y]
            heat = heatmap(col("rpm"), col(heat_y), f"{measure['title']} ({measure['unit']})")
        return {
            "kpis": compute_kpis(series, start, end, changes),
            "table": measure_rows(series, catalog, changes, start, end),
            "histograms": histograms,
            "heatmap": heat,
            "from": start - (info["t0"] or 0.0),
            "to": end - (info["t0"] or 0.0),
        }

    def session_events(self, info: dict[str, Any]) -> dict[str, Any]:
        t0 = info["t0"] or 0.0
        # Manques et refus viennent du poller : ils ne sont que dans la session d'origine, pas dans un recalcul.
        original = self.root / f"{info['id']}.sqlite"
        source = original if info["redecoded"] and original.exists() else self.path_of(info)
        with open_readonly(source) as db:
            counts = dict(db.execute("SELECT kind, COUNT(*) FROM event GROUP BY kind").fetchall())
            misses = dict(
                db.execute("SELECT detail, COUNT(*) FROM event WHERE kind = 'miss' GROUP BY detail").fetchall()
            )
            rows = db.execute("SELECT ts, kind, detail FROM event ORDER BY ts DESC LIMIT 300").fetchall()
        with open_readonly(self.path_of(info)) as db:
            catalog = self.signal_catalog(db)
            rates = db.execute("SELECT signal, COUNT(*), MIN(ts), MAX(ts) FROM sample GROUP BY signal").fetchall()
        signals = [
            {
                **catalog.get(name, {"name": name, "label": name, "unit": "", "status": ""}),
                "samples": count,
                "rate": count / (last - first) if last > first else None,
                "misses": misses.get(name, 0),
            }
            for name, count, first, last in sorted(rates)
        ]
        return {
            "counts": counts,
            "signals": signals,
            "events": [{"t": round(ts - t0, 1), "kind": kind, "detail": detail} for ts, kind, detail in rows],
        }

    def compare(self, a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
        def side(info: dict[str, Any]) -> dict[str, Any]:
            series = self.load_series(info)
            start, end = info["t0"] or 0.0, info["t1"] or 0.0
            with open_readonly(self.path_of(info)) as db:
                catalog = self.signal_catalog(db)
            changes = on_change_names(catalog)
            return {
                "session": info,
                "kpis": compute_kpis(series, start, end, changes),
                "stats": {row["id"]: row for row in measure_rows(series, catalog, changes, start, end)},
                "curves": pedal_curves(series, start, end, changes),
                "catalog": catalog,
            }

        return {"a": side(a), "b": side(b)}

    def tail(
        self, info: dict[str, Any], after: int, limit: int = 5000
    ) -> tuple[list[tuple[int, float, str, float]], bool]:
        with open_readonly(self.path_of(info)) as db:
            rows = db.execute(
                "SELECT rowid, ts, signal, value FROM sample WHERE rowid > ? ORDER BY rowid LIMIT ?", (after, limit)
            ).fetchall()
            ended = db.execute("SELECT ended_utc FROM session").fetchone()[0]
        return rows, bool(ended)


def _number(query: dict[str, list[str]], key: str, default: float) -> float:
    try:
        value = float(query[key][0])
    except (KeyError, IndexError, ValueError):
        return default
    return value if math.isfinite(value) else default


# ------------------------------------------------------------------- serveur ----


def make_handler(
    store: SessionStore,
    allowed_hosts: set[str],
    poll: float = 0.5,
    video: VideoService | None = None,
    board_status: Path | None = None,
) -> type[BaseHTTPRequestHandler]:
    responses = ResponseCache()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "ecu-dash"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _accepts_gzip(self) -> bool:
            return "gzip" in self.headers.get("Accept-Encoding", "")

        def _deliver(self, status: HTTPStatus, payload: Payload, content_type: str) -> None:
            """Envoie la réponse, ou 304 si le navigateur a déjà cette version (toujours revérifiée)."""
            compressed = payload.gz is not None and self._accepts_gzip()
            etag = f'"{payload.etag}-gz"' if compressed else f'"{payload.etag}"'
            unchanged = status == HTTPStatus.OK and etag in self.headers.get("If-None-Match", "")
            body = (payload.gz if compressed else payload.body) or b""
            self.send_response(HTTPStatus.NOT_MODIFIED if unchanged else status)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Vary", "Accept-Encoding")
            self.send_header("X-Content-Type-Options", "nosniff")
            if not unchanged:
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                if compressed:
                    self.send_header("Content-Encoding", "gzip")
            self.end_headers()
            if not unchanged:
                self.wfile.write(body)

        def _json(self, value: Any, status: HTTPStatus = HTTPStatus.OK) -> None:
            level = GZIP_LEVEL_ON_THE_FLY if self._accepts_gzip() else None
            self._deliver(status, make_payload(json.dumps(value, ensure_ascii=False).encode(), level), JSON_TYPE)

        def _session_json(
            self, infos: tuple[dict[str, Any], ...], key: tuple[Any, ...], compute: Callable[[], Any]
        ) -> None:
            """Calcule une réponse sur des trajets ; une seule fois si aucun n'est encore en cours d'enregistrement."""
            if any(info["live"] for info in infos):
                self._json(compute())
                return
            versions = tuple((info["file"], info["stamp"]) for info in infos)
            payload = responses.fetch((*key, *versions), lambda: json.dumps(compute(), ensure_ascii=False).encode())
            self._deliver(HTTPStatus.OK, payload, JSON_TYPE)

        def _host_allowed(self) -> bool:
            host = self.headers.get("Host", "")
            name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
            return not allowed_hosts or name in allowed_hosts

        def do_GET(self) -> None:
            if not self._host_allowed():
                self._json({"error": "host refused"}, HTTPStatus.FORBIDDEN)
                return
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            if url.path in STATIC_FILES:
                name, content_type = STATIC_FILES[url.path]
                path = STATIC_DIR / name
                stat = path.stat()
                payload = responses.fetch(("static", name, stat.st_mtime_ns, stat.st_size), path.read_bytes)
                self._deliver(HTTPStatus.OK, payload, content_type)
            elif url.path == "/api/sessions":
                self._json(
                    {
                        "sessions": store.list_sessions(),
                        "defs_version": store.defs.version if store.defs else None,
                        "measures": MEASURES,
                        "panels": PANELS,
                        "cockpit": COCKPIT,
                        "tiles": TILES,
                        "video": video is not None,
                    }
                )
            elif url.path == "/api/compare":
                self._compare(query)
            elif url.path == "/api/board" and board_status is not None:
                self._json(summarize(read_status(board_status), time.time()))
            elif match := re.fullmatch(r"/api/session/([^/]+)/(data|stats|events|live)", url.path):
                self._session(match.group(1), match.group(2), query)
            elif video is not None and (match := re.fullmatch(r"/api/video/([0-9a-f]{32})(/file)?", url.path)):
                if match.group(2):
                    self._video_file(video, match.group(1), "download" in query)
                else:
                    state = video.status(match.group(1))
                    self._json(state or {"error": "unknown video"}, HTTPStatus.OK if state else HTTPStatus.NOT_FOUND)
            else:
                self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

        def _refuse(self, status: HTTPStatus, message: str) -> None:
            self.close_connection = True  # le corps éventuel n'a pas été lu
            self._json({"error": message}, status)

        def do_POST(self) -> None:
            if not self._host_allowed():
                self._refuse(HTTPStatus.FORBIDDEN, "host refused")
            elif video is None or urlsplit(self.path).path != "/api/video":
                self._refuse(HTTPStatus.NOT_FOUND, "not found")
            elif self.headers.get_content_type() != "application/json":  # un formulaire d'un autre site ne passe pas
                self._refuse(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "JSON expected")
            else:
                self._video_request(video)

        def _video_request(self, service: VideoService) -> None:
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                length = -1
            if not 0 <= length <= MAX_VIDEO_REQUEST_BYTES:
                self._refuse(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "invalid body length")
                return
            try:
                body = json.loads(self.rfile.read(length))
            except ValueError:
                self._json({"error": "invalid JSON"}, HTTPStatus.BAD_REQUEST)
                return
            info = store.find(body.get("session", "")) if isinstance(body, dict) else None
            if info is None:
                self._json({"error": "unknown session"}, HTTPStatus.NOT_FOUND)
                return
            try:
                self._json(service.submit(info, parse_options(body, info)))
            except VideoError as exc:
                self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except VideoBusy as exc:
                self._json({"error": str(exc)}, HTTPStatus.TOO_MANY_REQUESTS)

        def do_DELETE(self) -> None:
            match = re.fullmatch(r"/api/video/([0-9a-f]{32})", urlsplit(self.path).path)
            if not self._host_allowed():
                self._refuse(HTTPStatus.FORBIDDEN, "host refused")
            elif video is None or match is None:
                self._refuse(HTTPStatus.NOT_FOUND, "not found")
            else:
                self._json({"cancelled": video.cancel(match.group(1))})

        def _video_file(self, service: VideoService, key: str, download: bool) -> None:
            path = service.path_of(key)
            if not path.is_file():
                self._json({"error": "video not available"}, HTTPStatus.NOT_FOUND)
                return
            size = path.stat().st_size
            first, last, status = 0, size - 1, HTTPStatus.OK
            if wanted := re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", "")):
                first = int(wanted.group(1))
                last = min(int(wanted.group(2)), last) if wanted.group(2) else last
                status = HTTPStatus.PARTIAL_CONTENT
                if first > last:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            self.send_response(status)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(last - first + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("X-Content-Type-Options", "nosniff")
            if status == HTTPStatus.PARTIAL_CONTENT:
                self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
            if download:
                self.send_header("Content-Disposition", f'attachment; filename="{service.name_of(key)}"')
            self.end_headers()
            try:
                with path.open("rb") as source:
                    source.seek(first)
                    remaining = last - first + 1
                    while remaining and (chunk := source.read(min(remaining, VIDEO_CHUNK_BYTES))):
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):  # lecteur fermé, ou saut ailleurs dans la vidéo
                self.close_connection = True

        def _compare(self, query: dict[str, list[str]]) -> None:
            a = store.find(query.get("a", [""])[0])
            b = store.find(query.get("b", [""])[0])
            if a is None or b is None:
                self._json({"error": "unknown session"}, HTTPStatus.NOT_FOUND)
                return
            self._session_json((a, b), ("compare",), lambda: store.compare(a, b))

        def _session(self, session_id: str, action: str, query: dict[str, list[str]]) -> None:
            info = store.find(session_id)
            if info is None:
                self._json({"error": "unknown session"}, HTTPStatus.NOT_FOUND)
            elif action == "data":
                self._session_json((info,), ("data",), lambda: store.session_data(info))
            elif action == "stats":
                scope = store.range_of(info, query)
                self._session_json((info,), ("stats", scope), lambda: store.session_stats(info, *scope))
            elif action == "events":
                self._session_json((info,), ("events",), lambda: store.session_events(info))
            else:
                self._stream(info, int(_number(query, "after", 0)))

        def _stream(self, info: dict[str, Any], after: int) -> None:
            """Direct (Server-Sent Events) : les nouvelles lignes, jusqu'à la fin de la session."""
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            t0 = info["t0"] or 0.0
            rate = CounterRate()
            keepalive = time.monotonic()
            try:
                while True:
                    rows, ended = store.tail(info, after)
                    if rows:
                        after = rows[-1][0]
                        samples = [[round(ts - t0, 3), name, round(value, 4)] for _, ts, name, value in rows]
                        for _, ts, name, value in rows:
                            if name == "fuel_counter":
                                samples += [
                                    [round(t - t0, 3), RATE_SIGNAL, round(v, 4)] for t, v in rate.feed(ts, value)
                                ]
                        self.wfile.write(f"data: {json.dumps({'rowid': after, 'samples': samples})}\n\n".encode())
                        self.wfile.flush()
                        keepalive = time.monotonic()
                    elif ended:
                        self.wfile.write(b"event: ended\ndata: {}\n\n")
                        self.wfile.flush()
                        return
                    elif time.monotonic() - keepalive > 5.0:
                        self.wfile.write(b": toujours la\n\n")
                        self.wfile.flush()
                        keepalive = time.monotonic()
                    time.sleep(poll)
            except (BrokenPipeError, ConnectionResetError):
                return

    return Handler


def make_server(
    store: SessionStore,
    host: str = "127.0.0.1",
    port: int = 8765,
    extra_hosts: tuple[str, ...] = (),
    video: VideoService | None = None,
    board_status: Path | None = None,
) -> ThreadingHTTPServer:
    # Sur une autre adresse, le filtre ne s'applique que si des noms sont donnés (`--allowed-host`).
    allowed = set(LOCAL_HOSTS) if host in LOCAL_HOSTS else set()
    if extra_hosts:
        allowed |= {host, *extra_hosts}
    server = ThreadingHTTPServer((host, port), make_handler(store, allowed, video=video, board_status=board_status))
    server.daemon_threads = True
    return server
