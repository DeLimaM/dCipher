"""Time-weighted statistics: a value counts as long as it stays the last known one."""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from itertools import accumulate
from operator import sub

from .measures import Measure, MeasureSource

HOLD_CAP_SECONDS = 30.0  # a value is not extended beyond this: beyond it, nothing is known
SHAPE_SLICES = 24  # the distribution drawn along a range bar: time per slice between the min and the max


class HeldValues:
    """Values and how long each one held: what the time-weighted statistics are made of. Equal values are grouped:
    a signal takes far fewer values than it has samples."""

    def __init__(self, pairs: Iterable[tuple[float, float]]) -> None:
        held: dict[float, float] = {}
        for value, duration in pairs:
            if duration > 0:
                held[value] = held.get(value, 0.0) + duration
        self.pairs = held.items()
        self.total = sum(held.values())

    @classmethod
    def within(
        cls, ts: Sequence[float], vs: Sequence[float], start: float, end: float, cap: float = HOLD_CAP_SECONDS
    ) -> tuple[HeldValues, range]:
        """How long each value is valid within [start, end], and the indices of the samples seen."""
        first = max(bisect_right(ts, start) - 1, 0)
        seen = range(first, max(bisect_right(ts, end), first))  # min and max cover them all, even those without weight
        if not seen:
            return cls([]), seen
        taken = ts[first : seen.stop]
        begins = [max(taken[0], start), *taken[1:]]
        stops = [*taken[1:], end]
        if cap != math.inf:
            stops = [b if b < (limit := t + cap) else limit for t, b in zip(taken, stops, strict=True)]
        # No list of pairs: a long trip has millions, which the garbage collector would walk again and again.
        durations = map(sub, stops, begins)
        return cls(zip(vs[first : seen.stop], durations, strict=True)), seen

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


@dataclass(frozen=True)
class ValueStats:
    """Time-weighted statistics: a value counts as long as it stays the last known one."""

    count: int
    covered_s: float
    min: float
    min_ts: float
    max: float
    max_ts: float
    mean: float
    stddev: float
    p05: float
    median: float
    p95: float
    shape: list[float]

    @classmethod
    def over(
        cls, ts: Sequence[float], vs: Sequence[float], start: float, end: float, cap: float = HOLD_CAP_SECONDS
    ) -> ValueStats | None:
        """Statistics of [start, end], None if no value holds there; each one holds `cap` seconds at most."""
        if not ts or end <= start:
            return None
        values, seen = HeldValues.within(ts, vs, start, end, cap)
        if values.total <= 0:
            return None
        mean = values.mean()
        p05, median, p95 = values.quantiles(0.05, 0.5, 0.95)
        window = vs[seen.start : seen.stop]
        low, high = min(window), max(window)
        return cls(
            count=seen.stop - max(bisect_left(ts, start), seen.start),
            covered_s=round(values.total, 1),
            min=low,
            min_ts=ts[seen.start + window.index(low)],
            max=high,
            max_ts=ts[seen.start + window.index(high)],
            mean=mean,
            stddev=values.stddev(mean),
            p05=p05,
            median=median,
            p95=p95,
            shape=values.shape(low, high),
        )

    def scaled(self, measure: Measure, source: MeasureSource) -> ValueStats:
        """The same statistics in the unit of `measure`."""
        return replace(
            self,
            min=measure.scaled(source, self.min),
            max=measure.scaled(source, self.max),
            mean=measure.scaled(source, self.mean),
            stddev=self.stddev * abs(source.factor),
            p05=measure.scaled(source, self.p05),
            median=measure.scaled(source, self.median),
            p95=measure.scaled(source, self.p95),
        )


# Over all trips, percentiles are read from an additive histogram: each trip counts its time per cell of this
# width (unit of the measure), the total adds the cells. Precision: half a cell.
# Over all trips, percentiles are read from an additive histogram: each trip counts its time per cell of this
# width (unit of the measure), the total adds the cells. Precision: half a cell.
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


class ValueBins:
    """Time spent per cell of width `step`: the histogram of a measure that adds up from trip to trip."""

    def __init__(self, step: float, cells: dict[int, float] | None = None) -> None:
        self.step = step
        self.cells = {} if cells is None else cells

    @classmethod
    def of(cls, pairs: Iterable[tuple[float, float]], step: float) -> ValueBins:
        """The cells of values and how long each one held."""
        bins = cls(step)
        for value, duration in pairs:
            bins._count(math.floor(value / step + 1e-9), duration)
        return bins

    @staticmethod
    def step_of(measure: Measure) -> float:
        """Width of the cells a measure is counted in: PERCENTILE_STEP, otherwise its last displayed digit."""
        return PERCENTILE_STEP.get(measure.id, 10.0**-measure.digits)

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

    def _count(self, key: int, seconds: float) -> None:
        self.cells[key] = self.cells.get(key, 0.0) + seconds


@dataclass(frozen=True)
class Extreme:
    """A value, the trip it comes from, and when: `t` seconds after the start of that trip."""

    value: float
    trip: str
    t: float
