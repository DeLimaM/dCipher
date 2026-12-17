"""One measure over all trips."""

import math
from collections.abc import Mapping

from .extreme import Extreme
from .measure import Measure
from .measure_moments import MeasureMoments
from .value_bins import ValueBins


class MeasureTotal:
    """Time-weighted moments, cells, extremes and the trip where they happened."""

    def __init__(self, measure: Measure) -> None:
        self.measure = measure
        self.trips = 0
        self.covered_s = 0.0
        self.low = Extreme(math.inf, "", 0.0)
        self.high = Extreme(-math.inf, "", 0.0)
        self.bins = ValueBins(ValueBins.step_of(measure))
        self._sum = self._squares = 0.0
        self._sources: list[str] = []

    def add(self, trip_id: str, t0: float, moments: MeasureMoments) -> None:
        """Adds the moments of one trip."""
        self.trips += 1
        self.bins.add(moments.bins)
        self.covered_s += moments.covered_s
        self._sum += moments.covered_s * moments.mean
        self._squares += moments.covered_s * (moments.stddev**2 + moments.mean**2)
        if moments.source not in self._sources:
            self._sources.append(moments.source)
        # Rounded like the times of a trip's series: the page finds exactly the sample of the extreme.
        if moments.min < self.low.value:
            self.low = Extreme(moments.min, trip_id, round(moments.min_ts - t0, 3))
        if moments.max > self.high.value:
            self.high = Extreme(moments.max, trip_id, round(moments.max_ts - t0, 3))

    def mean(self) -> float | None:
        """Time-weighted average."""
        return self._sum / self.covered_s if self.covered_s else None

    def stddev(self) -> float | None:
        """Time-weighted standard deviation."""
        mean = self.mean()
        return None if mean is None else math.sqrt(max(self._squares / self.covered_s - mean**2, 0.0))

    def status(self, statuses: Mapping[str, str]) -> str:
        """The status of the first of its signals that has one."""
        return next((statuses[source] for source in self._sources if statuses.get(source)), "")
