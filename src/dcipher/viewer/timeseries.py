"""Time series of a trip: how long a value holds, time-weighted statistics, resampling, point reduction."""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from itertools import accumulate
from typing import Any

from .measures import MEASURE_BY_ID, MEASURES, Series

HOLD_CAP_SECONDS = 30.0  # a value is not extended beyond this: beyond it, nothing is known
SHAPE_SLICES = 24  # the distribution drawn along a range bar: time per slice between the min and the max


class HeldValues:
    """Values and how long each one held: what the time-weighted statistics are made of."""

    def __init__(self, pairs: list[tuple[float, float]]) -> None:
        self.pairs = pairs
        self.total = sum(d for _, d in pairs)

    def mean(self) -> float:
        """Time-weighted average."""
        return sum(v * d for v, d in self.pairs) / self.total

    def stddev(self, mean: float) -> float:
        """Time-weighted standard deviation around `mean`."""
        return math.sqrt(sum(d * (v - mean) ** 2 for v, d in self.pairs) / self.total)

    def quantiles(self, *shares: float) -> list[float]:
        """For each share, the value under which that share of the time was spent."""
        ordered = sorted(self.pairs)
        elapsed = list(accumulate(d for _, d in ordered))
        return [ordered[min(bisect_left(elapsed, q * self.total), len(ordered) - 1)][0] for q in shares]

    def shape(self, low: float, high: float, slices: int = SHAPE_SLICES) -> list[float]:
        """Time per equal slice of [low, high]: the shape of the distribution along a range bar."""
        shape = [0.0] * slices
        width = high - low
        for value, duration in self.pairs:
            k = min(max(int((value - low) / width * slices), 0), slices - 1) if width > 0 else 0
            shape[k] += duration
        return [round(v, 1) for v in shape]


class ValueBins:
    """Time spent per cell of width `step`: the histogram of a measure that adds up from trip to trip."""

    def __init__(self, step: float, cells: dict[int, float] | None = None) -> None:
        self.step = step
        self.cells = {} if cells is None else cells

    @classmethod
    def of(cls, pairs: list[tuple[float, float]], step: float) -> ValueBins:
        """The cells of values and how long each one held."""
        bins = cls(step)
        for value, duration in pairs:
            bins._count(math.floor(value / step + 1e-9), duration)
        return bins

    def _count(self, key: int, seconds: float) -> None:
        self.cells[key] = self.cells.get(key, 0.0) + seconds

    def add(self, other: ValueBins) -> None:
        """Adds the cells of another trip."""
        for key, seconds in other.cells.items():
            self._count(key, seconds)

    def quantile(self, q: float, low: float, high: float) -> float | None:
        """Percentile approximated from the cell totals: the middle of the cell reached, bounded by the true min and
        max."""
        total = sum(self.cells.values())
        if total <= 0:
            return None
        target, accumulated = q * total, 0.0
        for key in sorted(self.cells):
            accumulated += self.cells[key]
            if accumulated >= target:
                return min(max((key + 0.5) * self.step, low), high)
        return high

    def shape(self, low: float, high: float) -> list[float]:
        """Shape of the distribution between `low` and `high`, each cell taken at its middle."""
        return HeldValues([((key + 0.5) * self.step, d) for key, d in self.cells.items()]).shape(low, high)


class TripSeries:
    """The samples of a trip by signal, and how long their values hold.

    `on_change`: broadcast signals, recorded on each change; their value stays valid until the next one. The others are
    not extended beyond HOLD_CAP_SECONDS.
    """

    def __init__(self, samples: Series, on_change: frozenset[str] = frozenset()) -> None:
        self.samples = samples
        self.on_change = on_change

    @staticmethod
    def on_change_names(catalog: dict[str, dict[str, Any]]) -> frozenset[str]:
        """The broadcast signals of a trip's catalogue."""
        return frozenset(n for n, entry in catalog.items() if str(entry.get("source", "")).startswith("can:"))

    def cap(self, name: str) -> float:
        """How long a value of `name` may be held."""
        return math.inf if name in self.on_change else HOLD_CAP_SECONDS

    # ------------------------------------------------------------------ measures ----

    def of_source(self, source: dict[str, Any]) -> tuple[list[float], list[float]]:
        """Samples of a source, without the raw values outside `valid` or in `skip`."""
        entry = self.samples.get(source["s"], ([], []))
        ts, vs = entry
        valid, skip = source.get("valid"), source.get("skip", ())
        if all((valid is None or v in valid) and v not in skip for v in vs):
            return entry
        kept = [(t, v) for t, v in zip(ts, vs, strict=True) if (valid is None or v in valid) and v not in skip]
        return [t for t, _ in kept], [v for _, v in kept]

    def source_of(self, measure: dict[str, Any]) -> dict[str, Any] | None:
        """The source giving this measure's value in this trip: the first one present."""
        return next((src for src in measure["sources"] if self.of_source(src)[0]), None)

    @staticmethod
    def scaled(measure: dict[str, Any], source: dict[str, Any], value: float) -> float:
        """Raw value of the source brought to the measure's unit: factor, offset, then optional ceiling."""
        value = value * source.get("k", 1.0) + source.get("b", 0.0)
        cap = measure.get("cap")
        return min(value, cap) if cap is not None else value

    def first(self, measure_id: str) -> float | None:
        """The first value of a measure in its unit, invalid and skipped values aside."""
        measure = MEASURE_BY_ID[measure_id]
        source = self.source_of(measure)
        if source is None:
            return None
        return self.scaled(measure, source, self.of_source(source)[1][0])

    # ------------------------------------------------------------------ 1 Hz grid ----

    @staticmethod
    def hold(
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

    def signal_column(self, name: str, start: float, n: int) -> list[float | None]:
        """A raw signal at 1 Hz, None throughout if the trip does not have it."""
        if name not in self.samples:
            return [None] * n
        return self.hold(*self.samples[name], start, n, cap=self.cap(name))

    def measure_column(self, measure_id: str, start: float, n: int) -> list[float | None]:
        """A measure at 1 Hz, in its unit."""
        measure = MEASURE_BY_ID[measure_id]
        source = self.source_of(measure)
        if source is None:
            return [None] * n
        column = self.hold(*self.of_source(source), start, n, cap=self.cap(source["s"]))
        return [None if v is None else self.scaled(measure, source, v) for v in column]

    # ---------------------------------------------------------------- statistics ----

    @staticmethod
    def held(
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

    @classmethod
    def stats(
        cls, ts: list[float], vs: list[float], start: float, end: float, cap: float = HOLD_CAP_SECONDS
    ) -> dict[str, Any] | None:
        """Time-weighted statistics: a value counts as long as it stays the last known one."""
        if not ts or end <= start:
            return None
        pairs, seen = cls.held(ts, vs, start, end, cap)
        if not pairs:
            return None
        values = HeldValues(pairs)
        mean = values.mean()
        p05, median, p95 = values.quantiles(0.05, 0.5, 0.95)
        low = min(seen, key=vs.__getitem__)
        high = max(seen, key=vs.__getitem__)
        return {
            "count": sum(1 for i in seen if ts[i] >= start),
            "covered_s": round(values.total, 1),
            "min": vs[low],
            "min_ts": ts[low],
            "max": vs[high],
            "max_ts": ts[high],
            "mean": mean,
            "stddev": values.stddev(mean),
            "p05": p05,
            "median": median,
            "p95": p95,
            "shape": values.shape(vs[low], vs[high]),
        }

    def measure_rows(self, catalog: dict[str, dict[str, Any]], start: float, end: float) -> list[dict[str, Any]]:
        """Statistics of a span, one row per measure, in the measure's unit."""
        rows = []
        for measure in MEASURES:
            source = self.source_of(measure)
            if source is None or measure.get("state"):
                continue
            name = source["s"]
            stats = self.stats(*self.of_source(source), start, end, self.cap(name))
            if stats is None:
                continue
            scaled = ("min", "max", "mean", "p05", "median", "p95")
            rows.append(
                {
                    **stats,
                    **{key: self.scaled(measure, source, stats[key]) for key in scaled},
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

    # -------------------------------------------------------------------- points ----

    @staticmethod
    def downsample(ts: list[float], vs: list[float], limit: int) -> tuple[list[float], list[float]]:
        """Keeps the minimum and maximum of each interval: extremes stay visible."""
        if len(ts) <= limit:
            return ts, vs
        size = max(len(ts) * 2 // limit, 2)
        out_t: list[float] = []
        out_v: list[float] = []
        for i in range(0, len(ts), size):
            part = range(i, min(i + size, len(ts)))
            low = min(part, key=vs.__getitem__)
            high = max(part, key=vs.__getitem__)
            for k in sorted({low, high}):
                out_t.append(ts[k])
                out_v.append(vs[k])
        return out_t, out_v
