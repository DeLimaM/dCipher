"""The sum of all trips, in the form the browser reads."""

from ...application.trips.trips_overview import TripsOverview
from ...domain.analysis.all_trips import SUMMED_KPIS, AllTrips
from ...domain.analysis.extreme import Extreme
from ...domain.analysis.measure_total import MeasureTotal
from ...domain.analysis.trip_totals import TripTotals
from ...domain.trip.trip_description import TripDescription
from .bands_presenter import BandsPresenter
from .heat_map_presenter import HeatMapPresenter


class AllTripsPresenter:
    """Writes the totals, one line per trip and one line per measure."""

    def present(self, overview: TripsOverview) -> dict[str, object]:
        """Everything the All trips page shows."""
        total = overview.total
        return {
            "totals": self._totals(total),
            "trips": [self._trip(trip, totals) for trip, totals in total.trips],
            "histograms": {
                ident: {**BandsPresenter(ident).present(counts), "trips": total.band_trips[ident]}
                for ident, counts in total.bands.items()
            },
            "heatmap": self._heat_map(total),
            "table": [self._measure(measure, overview.statuses) for measure in total.measures()],
            "speed_hist": total.speed_profile(),
        }

    @staticmethod
    def _totals(total: AllTrips) -> dict[str, object]:
        return {
            "trips": len(total.trips),
            **total.sums,
            "avg_speed_moving": total.avg_speed_moving(),
            "fuel_l": total.fuel_l(),
            "fuel_km": total.fuel_km,
            "fuel_sources": total.fuel_sources,
            "l100": total.l100(),
            "eco_share": total.eco_share(),
        }

    @staticmethod
    def _trip(trip: TripDescription, totals: TripTotals) -> dict[str, object]:
        indicators = totals.kpis
        speed = totals.measures.get("speed")
        return {
            "id": trip.id,
            "started": trip.started,
            "t0": trip.t0,
            **{name: getattr(indicators, name) for name in SUMMED_KPIS},
            "fuel_l": indicators.fuel_calc_l,
            "l100": indicators.l100_calc,
            "eco_share": indicators.eco_share,
            "eco_known_s": indicators.eco_known_s,
            "top_speed": speed.max if speed else None,
            "coolant_start": totals.coolant_start,
        }

    @staticmethod
    def _heat_map(total: AllTrips) -> dict[str, object] | None:
        found = total.heat_map()
        if found is None:
            return None
        heat_map, trips = found
        return {**(HeatMapPresenter().present(heat_map) or {}), "trips": trips}

    def _measure(self, total: MeasureTotal, statuses: dict[str, str]) -> dict[str, object]:
        measure, low, high = total.measure, total.low, total.high
        return {
            "id": measure.id,
            "label": measure.title,
            "unit": measure.unit,
            "type": measure.kind,
            "digits": measure.digits,
            "status": total.status(statuses),
            "trips": total.trips,
            "covered_s": round(total.covered_s, 1),
            "mean": total.mean(),
            "stddev": total.stddev(),
            "p05": total.bins.quantile(0.05, low.value, high.value),
            "median": total.bins.quantile(0.5, low.value, high.value),
            "p95": total.bins.quantile(0.95, low.value, high.value),
            "shape": total.bins.shape(low.value, high.value),
            **self._extreme("min", low),
            **self._extreme("max", high),
        }

    @staticmethod
    def _extreme(name: str, extreme: Extreme) -> dict[str, object]:
        return {name: extreme.value, f"{name}_trip": extreme.trip, f"{name}_t": extreme.t}
