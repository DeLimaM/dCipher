"""Time spent per band of a measure."""

from bisect import bisect_right

from .measure import Measure
from .measure_catalog import MEASURE_BY_ID
from .trip_series import Column

RPM_EDGES = (0, 800, 1200, 1600, 2000, 2500, 3000, 4000, 7000)
SPEED_EDGES = (0, 1, 10, 30, 50, 70, 90, 110, 130, 250)
PEDAL_EDGES = (0, 1, 10, 20, 30, 40, 50, 60, 70, 80, 90, 101)
BOOST_BAR_EDGES = (-0.5, 0.05, 0.2, 0.4, 0.6, 0.8, 1, 1.2, 1.5, 3)  # up to 0.05: no boost
HISTOGRAMS = {
    "rpm": ("Time by engine speed", RPM_EDGES),
    "speed": ("Time by speed", SPEED_EDGES),
    "pedal": ("Time by pedal", PEDAL_EDGES),
    "boost": ("Time by boost pressure", BOOST_BAR_EDGES),
}


class Bands:
    """The bands of one measure of HISTOGRAMS."""

    def __init__(self, measure_id: str) -> None:
        self.measure: Measure = MEASURE_BY_ID[measure_id]
        self.title, self.edges = HISTOGRAMS[measure_id]

    def count(self, column: Column) -> list[int]:
        """Seconds of a 1 Hz column in each band."""
        counts = [0] * (len(self.edges) - 1)
        for value in column:
            if value is not None:
                index = bisect_right(self.edges, value) - 1
                if 0 <= index < len(counts):
                    counts[index] += 1
        return counts

    def labels(self) -> list[str]:
        """The text of each band."""
        tops = [min(top, 100) if self.edges[-1] == 101 else top for top in self.edges[1:]]
        return [f"{low:g}–{top:g}" for low, top in zip(self.edges, tops, strict=False)]
