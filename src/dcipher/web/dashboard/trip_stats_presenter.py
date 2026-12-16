"""The statistics of a trip, in the form the browser reads."""

from ...application.trips.trip_stats import TripStats
from ...domain.analysis.gg_cloud import GGCloud
from ...domain.analysis.measure_row import MeasureRow
from .bands_presenter import BandsPresenter
from .heat_map_presenter import HeatMapPresenter


class TripStatsPresenter:
    """Writes the statistics of a trip; times in seconds since its start, like those of its curves."""

    def present(self, stats: TripStats) -> dict[str, object]:
        """Everything the Statistics page shows."""
        return {
            "kpis": vars(stats.indicators),
            "phases": stats.phases,
            "speed_hist": stats.speed_profile,
            "gg": self._cloud(stats.gg_cloud),
            "table": [self._row(row, stats.t0) for row in stats.table],
            "histograms": {ident: BandsPresenter(ident).present(c) for ident, c in stats.band_counts.items()},
            "heatmap": HeatMapPresenter().present(stats.heat_map),
            "from": stats.start - stats.t0,
            "to": stats.end - stats.t0,
        }

    @staticmethod
    def _cloud(cloud: GGCloud | None) -> dict[str, object] | None:
        return None if cloud is None else dict(vars(cloud))

    @staticmethod
    def _row(row: MeasureRow, t0: float) -> dict[str, object]:
        """A line of the table; the page jumps to the times of the extremes."""
        stats, measure = row.stats, row.measure
        return {
            "count": stats.count,
            "covered_s": stats.covered_s,
            "min": stats.min,
            "max": stats.max,
            "mean": stats.mean,
            "stddev": stats.stddev,
            "p05": stats.p05,
            "median": stats.median,
            "p95": stats.p95,
            "shape": stats.shape,
            "id": measure.id,
            "name": row.signal,
            "label": measure.title,
            "unit": measure.unit,
            "type": measure.kind,
            "digits": measure.digits,
            "status": row.status,
            "min_t": round(stats.min_ts - t0, 3),
            "max_t": round(stats.max_ts - t0, 3),
        }
