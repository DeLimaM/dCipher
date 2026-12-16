"""The samples of a trip."""

import math
from collections.abc import Iterable

from ..trip.recorded_signal import RecordedSignal
from .held_values import HOLD_CAP_SECONDS
from .measure import Measure
from .measure_source import MeasureSource

Curve = tuple[list[float], list[float]]  # times and values
Samples = dict[str, Curve]  # by signal
Column = list[float | None]  # one value per second


class TripSeries:
    """The samples of a trip by signal, and how long their values hold.

    `on_change`: broadcast signals, recorded on each change; their value stays valid until the next one. The others are
    not extended beyond HOLD_CAP_SECONDS.
    """

    def __init__(self, samples: Samples, on_change: frozenset[str] = frozenset()) -> None:
        self.samples = samples
        self.on_change = on_change
        self._filtered: dict[MeasureSource, Curve] = {}

    def __len__(self) -> int:
        return sum(len(ts) for ts, _ in self.samples.values())

    @staticmethod
    def on_change_among(signals: Iterable[RecordedSignal]) -> frozenset[str]:
        """Those of `signals` the car broadcasts."""
        return frozenset(signal.name for signal in signals if (signal.source or "").startswith("can:"))

    def cap(self, signal: str) -> float:
        """How long a value of `signal` may be held."""
        return math.inf if signal in self.on_change else HOLD_CAP_SECONDS

    def of_source(self, source: MeasureSource) -> Curve:
        """Samples of a source, without the raw values outside `valid` or in `skip`."""
        curve = self.samples.get(source.signal, ([], []))
        if source.valid is None and not source.skip:
            return curve
        found = self._filtered.get(source)
        if found is None:
            found = self._filtered[source] = self._keep(curve, source)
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
        return self.hold(*self.samples[name], start, seconds, cap=self.cap(name))

    def measure_column(self, measure: Measure, start: float, seconds: int) -> Column:
        """A measure at 1 Hz, in its unit."""
        source = self.source_of(measure)
        if source is None:
            return [None] * seconds
        column = self.hold(*self.of_source(source), start, seconds, cap=self.cap(source.signal))
        return [None if value is None else measure.scaled(source, value) for value in column]

    @staticmethod
    def hold(
        ts: list[float], vs: list[float], start: float, n: int, *, step: float = 1.0, cap: float = HOLD_CAP_SECONDS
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

    @staticmethod
    def downsample(ts: list[float], vs: list[float], limit: int) -> Curve:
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

    @staticmethod
    def _keep(curve: Curve, source: MeasureSource) -> Curve:
        ts, vs = curve
        values = set(vs)
        wanted = {v for v in values if (source.valid is None or v in source.valid) and v not in source.skip}
        if len(wanted) == len(values):
            return curve
        kept = [(t, v) for t, v in zip(ts, vs, strict=True) if v in wanted]
        return [t for t, _ in kept], [v for _, v in kept]
