"""Time series of a trip: how long a value holds, time-weighted statistics, resampling, point reduction."""

from __future__ import annotations

import math
from bisect import bisect_right
from collections import deque
from collections.abc import Iterable
from itertools import pairwise
from typing import Any

from .measures import (
    COUNTER_L100_SIGNAL,
    COUNTER_LH_PER_CPS,
    COUNTER_MG_PER_STROKE,
    COUNTER_QTY_SIGNAL,
    MEASURE_BY_ID,
    MEASURES,
    RATE_SIGNAL,
    scaled,
    source_of,
    source_series,
)

HOLD_CAP_SECONDS = 30.0  # a value is not extended beyond this: beyond it, nothing is known
SHAPE_SLICES = 24  # the distribution drawn along a range bar: time per slice between the min and the max


COUNTER_MODULO = 256


COUNTER_MAX_STEP = 64  # larger jump: counter reset, not fuel


def measure_rows(
    series: dict[str, tuple[list[float], list[float]]],
    catalog: dict[str, dict[str, Any]],
    changes: frozenset[str],
    start: float,
    end: float,
) -> list[dict[str, Any]]:
    """Statistics of a span, one row per measure, in the measure's unit."""
    rows = []
    for measure in MEASURES:
        source = source_of(measure, series)
        if source is None or measure.get("state"):
            continue
        name = source["s"]
        stats = weighted_stats(*source_series(source, series), start, end, cap_for(name, changes))
        if stats is None:
            continue
        values = {key: scaled(measure, source, stats[key]) for key in ("min", "max", "mean", "p05", "median", "p95")}
        rows.append(
            {
                **stats,
                **values,
                "stddev": stats["stddev"] * abs(source.get("k", 1.0)),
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
    """Broadcast frames: recorded on each change, their value stays valid until the next one."""
    return frozenset(n for n, entry in catalog.items() if str(entry.get("source", "")).startswith("can:"))


def cap_for(name: str, on_change: frozenset[str]) -> float:
    """How long a value of `name` may be held: without limit for signals seen on change."""
    return math.inf if name in on_change else HOLD_CAP_SECONDS


class CounterRate:
    """Converts the fuel counter (modulo 256, seen on changes) into smoothed counts/s.

    Each point is the mean over the last WINDOW seconds, dated at the middle of that window. After a fuel cut-off the
    window restarts at the first change, so points stay in time order behind the zeros of the cut-off.
    """

    WINDOW = 2.0
    MIN_SPAN = 0.5  # shorter window after a start or a cut-off: too few counts for a rate
    EMIT_EVERY = 1.0
    GAP = 2.0  # no change for this long: fuel cut off, zero flow
    RESTART = 0.1  # age given to the window at the first change after a cut-off

    def __init__(self) -> None:
        self._previous: tuple[float, float] | None = None
        self._since = 0.0
        self._steps: deque[tuple[float, float]] = deque()
        self._last_emit = float("-inf")

    def feed(self, ts: float, value: float) -> list[tuple[float, float]]:
        """Points of the rate completed by one counter reading."""
        out: list[tuple[float, float]] = []
        if self._previous is None:
            self._previous = (ts, value)
            self._since = ts
            return out
        last_ts, last_value = self._previous
        self._previous = (ts, value)
        if ts - last_ts > self.GAP:
            out += [(last_ts + 1.0, 0.0), (ts - self.RESTART, 0.0)]
            self._steps.clear()
            self._since = ts - self.RESTART
        step = (value - last_value) % COUNTER_MODULO
        if step <= COUNTER_MAX_STEP:
            self._steps.append((ts, step))
        while self._steps and ts - self._steps[0][0] >= self.WINDOW:
            self._steps.popleft()
        span = min(self.WINDOW, ts - self._since)
        if span >= self.MIN_SPAN and ts - self._last_emit >= self.EMIT_EVERY:
            out.append((ts - span / 2, sum(s for _, s in self._steps) / span))
            self._last_emit = ts
        return out


class CounterFlow:
    """Fuel counter, vehicle speed and engine speed, read in time order, into the counter rate and what it gives.

    Over the window of each rate point: the consumption is the rate over the mean speed, left out below MIN_KMH
    (standing still, litres per 100 km mean nothing); the injected quantity is the rate over the mean engine speed,
    left out below MIN_RPM (engine stopped, no injection to share it out).
    """

    MIN_KMH = 5.0
    MIN_RPM = 300.0
    KEPT_S = 30.0
    INPUTS = ("fuel_counter", "speed_can", "rpm_can")

    def __init__(self) -> None:
        self._rate = CounterRate()
        self._speeds: deque[tuple[float, float]] = deque()
        self._rpms: deque[tuple[float, float]] = deque()

    def feed(self, ts: float, name: str, value: float) -> list[tuple[str, float, float]]:
        """Computed points (signal, time, value) completed by one sample of any signal."""
        if name in ("speed_can", "rpm_can"):
            kept = self._speeds if name == "speed_can" else self._rpms
            kept.append((ts, value))
            while ts - kept[0][0] > self.KEPT_S:
                kept.popleft()
            return []
        if name != "fuel_counter":
            return []
        out: list[tuple[str, float, float]] = []
        for t, cps in self._rate.feed(ts, value):
            out.append((RATE_SIGNAL, t, cps))
            start, end = t - CounterRate.WINDOW / 2, t + CounterRate.WINDOW / 2
            speed = _window_mean(self._speeds, start, end)
            if speed is not None and speed >= self.MIN_KMH:
                out.append((COUNTER_L100_SIGNAL, t, cps * COUNTER_LH_PER_CPS * 100 / speed))
            rpm = _window_mean(self._rpms, start, end)
            if rpm is not None and rpm >= self.MIN_RPM:
                out.append((COUNTER_QTY_SIGNAL, t, cps * COUNTER_MG_PER_STROKE / rpm))
        return out


def _window_mean(kept: deque[tuple[float, float]], start: float, end: float) -> float | None:
    values = [v for t, v in kept if start <= t <= end]
    return sum(values) / len(values) if values else None


def counter_series(rows: Iterable[tuple[float, str, float]]) -> dict[str, tuple[list[float], list[float]]]:
    """The computed series of a trip, from its samples (time, signal, value) in time order."""
    flow = CounterFlow()
    out: dict[str, tuple[list[float], list[float]]] = {}
    for ts, name, value in rows:
        for signal, t, v in flow.feed(ts, name, value):
            entry = out.setdefault(signal, ([], []))
            entry[0].append(t)
            entry[1].append(v)
    return out


def counter_total(values: list[float]) -> float:
    """Total count over the readings, wraps included, jumps too large left out."""
    return sum(step for step in ((b - a) % COUNTER_MODULO for a, b in pairwise(values)) if step <= COUNTER_MAX_STEP)


def weighted_pairs(
    ts: list[float], vs: list[float], start: float, end: float, cap: float = HOLD_CAP_SECONDS
) -> tuple[list[tuple[float, float]], list[int]]:
    """Each value and how long it is valid within [start, end], and the indices of the measures seen."""
    first = max(bisect_right(ts, start) - 1, 0)
    pairs: list[tuple[float, float]] = []
    seen: list[int] = []  # min and max cover all measures, even those without weight in the average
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
    """Time-weighted statistics: a value counts as long as it stays the last known one."""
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
        "shape": shape_of(pairs, vs[low], vs[high]),
    }


def shape_of(pairs: list[tuple[float, float]], low: float, high: float, slices: int = SHAPE_SLICES) -> list[float]:
    """Time per equal slice of [low, high]: the shape of the distribution along a range bar."""
    shape = [0.0] * slices
    width = high - low
    for value, duration in pairs:
        k = min(max(int((value - low) / width * slices), 0), slices - 1) if width > 0 else 0
        shape[k] += duration
    return [round(v, 1) for v in shape]


def value_bins(pairs: list[tuple[float, float]], step: float) -> dict[int, float]:
    """Time spent per cell of width `step`: the additive histogram of a measure."""
    bins: dict[int, float] = {}
    for value, duration in pairs:
        key = math.floor(value / step + 1e-9)
        bins[key] = bins.get(key, 0.0) + duration
    return bins


def bins_quantile(bins: dict[int, float], step: float, q: float, low: float, high: float) -> float | None:
    """Percentile approximated from the cell totals: the middle of the cell reached, bounded by the true min and max."""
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
    """Resamples keeping the last value, without extending it beyond the ceiling."""
    out: list[float | None] = []
    i = 0
    for k in range(n):
        t = start + k * step
        while i < len(ts) and ts[i] <= t:
            i += 1
        out.append(vs[i - 1] if i and t - ts[i - 1] <= cap else None)
    return out


def first_value(series: dict[str, tuple[list[float], list[float]]], measure_id: str) -> float | None:
    """The first value of a measure in its unit, from the first source present, invalid and skipped values aside."""
    measure = MEASURE_BY_ID[measure_id]
    source = source_of(measure, series)
    if source is None:
        return None
    _, vs = source_series(source, series)
    return scaled(measure, source, vs[0]) if vs else None


def measure_column(
    series: dict[str, tuple[list[float], list[float]]],
    measure_id: str,
    start: float,
    n: int,
    on_change: frozenset[str],
) -> list[float | None]:
    """A measure at 1 Hz, in its unit, from the first source present."""
    source = source_of(MEASURE_BY_ID[measure_id], series)
    if source is None:
        return [None] * n
    measure = MEASURE_BY_ID[measure_id]
    column = hold_column(*source_series(source, series), start, n, cap=cap_for(source["s"], on_change))
    return [None if v is None else scaled(measure, source, v) for v in column]


def downsample(ts: list[float], vs: list[float], limit: int) -> tuple[list[float], list[float]]:
    """Keeps the minimum and maximum of each interval: extremes stay visible."""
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
