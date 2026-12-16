"""A line of the statistics table."""

from dataclasses import dataclass

from .measure import Measure
from .value_stats import ValueStats


@dataclass(frozen=True)
class MeasureRow:
    """The statistics of a measure, in its unit, the signal that gave it and the status of that signal."""

    measure: Measure
    signal: str
    status: str
    stats: ValueStats
