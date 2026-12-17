"""The statistics of a trip, or of a part of one."""

from dataclasses import dataclass

from ...domain.analysis.gg_cloud import GGCloud
from ...domain.analysis.heat_map import HeatMap
from ...domain.analysis.measure_row import MeasureRow
from ...domain.analysis.phase_run import PhaseRun
from ...domain.analysis.trip_indicators import TripIndicators


@dataclass(frozen=True)
class TripStats:
    """Everything the statistics page shows between two instants; `t0`: start of the trip."""

    t0: float
    start: float
    end: float
    indicators: TripIndicators
    phases: list[PhaseRun]
    speed_profile: list[float]
    gg_cloud: GGCloud | None
    table: list[MeasureRow]
    band_counts: dict[str, list[int]]
    heat_map: HeatMap | None
