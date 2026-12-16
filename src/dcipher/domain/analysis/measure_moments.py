"""What one trip says about a measure, in a form that adds up."""

from __future__ import annotations

from dataclasses import dataclass

from .held_values import HeldValues
from .measure_row import MeasureRow
from .span import Span
from .value_bins import ValueBins


@dataclass(frozen=True)
class MeasureMoments:
    """What the mean, deviation, extremes and percentiles of a measure need to add up from trip to trip."""

    source: str
    covered_s: float
    mean: float
    stddev: float
    min: float
    min_ts: float
    max: float
    max_ts: float
    bins: ValueBins

    @classmethod
    def of(cls, span: Span, row: MeasureRow) -> MeasureMoments:
        """The moments of one line of the table of a whole trip."""
        series, measure = span.series, row.measure
        source = next(source for source in measure.sources if source.signal == row.signal)
        ts, vs = series.of_source(source)
        low, high = min(vs), max(vs)  # whole trip: the extremes cover the whole series
        held, _ = HeldValues.within(ts, vs, span.start, span.end, series.cap(row.signal))
        scaled = ((measure.scaled(source, value), seconds) for value, seconds in held.pairs)
        return cls(
            source=row.signal,
            covered_s=row.stats.covered_s,
            mean=row.stats.mean,
            stddev=row.stats.stddev,
            min=measure.scaled(source, low),
            min_ts=ts[vs.index(low)],
            max=measure.scaled(source, high),
            max_ts=ts[vs.index(high)],
            bins=ValueBins.of(scaled, ValueBins.step_of(measure)),
        )
