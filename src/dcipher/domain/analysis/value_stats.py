"""Statistics of a signal between two instants."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass, replace

from .held_values import HOLD_CAP_SECONDS, HeldValues
from .measure import Measure
from .measure_source import MeasureSource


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
