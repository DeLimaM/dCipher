"""The samples of a trip."""

import math
from array import array
from collections.abc import Iterable, Sequence
from itertools import accumulate
from operator import sub

from ..trips import RecordedSignal
from .measures import Measure, MeasureSource
from .statistics import HOLD_CAP_SECONDS

Curve = tuple[Sequence[float], Sequence[float]]  # times and values
Samples = dict[str, Curve]  # by signal
Column = list[float | None]  # one value per second

STEADY_STEP = 0.05  # s, the period of the accelerations in a trip
STEADY_REACH = 10  # steps on each side that weigh in a steady value, less and less: half a second, as the ball


class TripSeries:
    """The samples of a trip by signal, and how long their values hold.

    `on_change`: broadcast signals, recorded on each change; their value stays valid until the next one. The others are
    not extended beyond HOLD_CAP_SECONDS.
    """

    def __init__(self, samples: Samples, on_change: frozenset[str] = frozenset()) -> None:
        self.samples = samples
        self.on_change = on_change
        self._filtered: dict[MeasureSource, Curve] = {}
        self._counted: dict[MeasureSource, Curve] = {}

    def __len__(self) -> int:
        return sum(len(ts) for ts, _ in self.samples.values())

    def cap(self, signal: str) -> float:
        """How long a value of `signal` may be held."""
        return math.inf if signal in self.on_change else HOLD_CAP_SECONDS

    def of_source(self, source: MeasureSource) -> Curve:
        """Samples of a source, without the raw values outside `valid` or in `skip`, those up to `rest` at 0."""
        curve = self.samples.get(source.signal, ([], []))
        if source.valid is None and not source.skip and source.rest is None:
            return curve
        found = self._filtered.get(source)
        if found is None:
            found = self._filtered[source] = _cleaned(curve, source)
        return found

    def counted(self, measure: Measure, source: MeasureSource) -> Curve:
        """What the statistics of a measure are made of: the samples of its source, without what shakes the car for a
        `steady` one, and none above its `cap`, which would otherwise weigh in the mean."""
        curve = self.of_source(source)
        if not measure.steady and measure.cap is None:
            return curve
        found = self._counted.get(source)
        if found is None:
            found = _steady(curve) if measure.steady else curve
            if measure.cap is not None:
                found = _capped(found, (measure.cap - source.offset) / source.factor)
            self._counted[source] = found
        return found

    def source_of(self, measure: Measure) -> MeasureSource | None:
        """The source giving this measure's value in this trip: the first one present."""
        return next((source for source in measure.sources if self.of_source(source)[0]), None)

    def first(self, measure: Measure) -> float | None:
        """The first value of a measure in its unit, invalid and skipped values aside."""
        source = self.source_of(measure)
        return None if source is None else measure.scaled(source, self.of_source(source)[1][0])

    def signal_column(self, name: str, start: float, seconds: int) -> Column:
        """A raw signal at 1 Hz, None throughout if the trip does not have it."""
        if name not in self.samples:
            return [None] * seconds
        return hold(*self.samples[name], start, seconds, cap=self.cap(name))

    def measure_column(self, measure: Measure, start: float, seconds: int) -> Column:
        """A measure at 1 Hz, in its unit."""
        source = self.source_of(measure)
        if source is None:
            return [None] * seconds
        column = hold(*self.counted(measure, source), start, seconds, cap=self.cap(source.signal))
        return [None if value is None else measure.scaled(source, value) for value in column]


def empty_curve() -> tuple[array[float], array[float]]:
    """A curve to fill: 16 bytes per sample, where lists take 64. A long trip has millions."""
    return array("d"), array("d")


def broadcast_among(signals: Iterable[RecordedSignal]) -> frozenset[str]:
    """Those of `signals` the car broadcasts."""
    return frozenset(signal.name for signal in signals if (signal.source or "").startswith("can:"))


def hold(
    ts: Sequence[float],
    vs: Sequence[float],
    start: float,
    n: int,
    *,
    step: float = 1.0,
    cap: float = HOLD_CAP_SECONDS,
) -> Column:
    """Resamples keeping the last value, without extending it beyond the ceiling."""
    out: Column = []
    i = 0
    for k in range(n):
        t = start + k * step
        while i < len(ts) and ts[i] <= t:
            i += 1
        out.append(vs[i - 1] if i and t - ts[i - 1] <= cap else None)
    return out


def _steady(curve: Curve) -> Curve:
    """The mean around each instant, each neighbour weighing less the further it is: two sliding means in a row. The
    first and the last value are held outside the trip."""
    ts, vs = curve
    if not ts:
        return curve
    count = int((ts[-1] - ts[0]) / STEADY_STEP + 1e-6) + 1
    held = [value for value in hold(ts, vs, ts[0], count, step=STEADY_STEP, cap=math.inf) if value is not None]
    padding = STEADY_REACH - 1
    values = [held[0]] * padding + held + [held[-1]] * padding
    for _ in range(2):
        sums = list(accumulate(values, initial=0.0))
        values = [total / STEADY_REACH for total in map(sub, sums[STEADY_REACH:], sums)]
    # Rounded: far fewer values than samples, which the statistics group.
    return array("d", (ts[0] + k * STEADY_STEP for k in range(count))), array("d", (round(v, 3) for v in values))


def _capped(curve: Curve, ceiling: float) -> Curve:
    ts, vs = curve
    return ts, array("d", (min(value, ceiling) for value in vs))


def _cleaned(curve: Curve, source: MeasureSource) -> Curve:
    ts, vs = curve
    values = set(vs)
    rest = -math.inf if source.rest is None else source.rest
    wanted = {
        v: 0.0 if v <= rest else v
        for v in values
        if (source.valid is None or v in source.valid) and v not in source.skip
    }
    if len(wanted) == len(values) and all(raw == kept for raw, kept in wanted.items()):
        return curve
    kept_ts, kept_vs = empty_curve()
    for t, v in zip(ts, vs, strict=True):
        if v in wanted:
            kept_ts.append(t)
            kept_vs.append(wanted[v])
    return kept_ts, kept_vs
