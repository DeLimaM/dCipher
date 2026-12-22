"""The results of the actions, in the form the browser reads."""

from itertools import chain, pairwise

from ...application.answers import TripData, TripEvents, TripsOverview, TripStats
from ...domain.analysis.driving import HEAT_RPM_STEP, Bands, GGCloud, HeatMap
from ...domain.analysis.series import Curve
from ...domain.analysis.span import MeasureRow
from ...domain.analysis.statistics import Extreme
from ...domain.analysis.totals import SUMMED_KPIS, AllTrips, MeasureTotal, TripTotals
from ...domain.trips import SignalRate, TripDescription


class BandsPresenter:
    """Writes the time spent per band of one measure."""

    def __init__(self, measure_id: str) -> None:
        self._bands = Bands(measure_id)

    def present(self, counts: list[int]) -> dict[str, object]:
        """The bands with their label and share of the total, and what is needed to display them."""
        total = sum(counts) or 1
        return {
            "title": self._bands.title,
            "unit": self._bands.measure.unit,
            "type": self._bands.measure.kind,
            "bands": [
                {"label": label, "seconds": seconds, "share": seconds / total}
                for label, seconds in zip(self._bands.labels(), counts, strict=True)
            ],
        }


class HeatMapPresenter:
    """Writes an engine map with its axes."""

    def present(self, heat_map: HeatMap | None) -> dict[str, object] | None:
        """The map, None without one."""
        if heat_map is None:
            return None
        return {
            "x_step": HEAT_RPM_STEP,
            "x_label": "Engine speed (rpm)",
            "y_label": f"{heat_map.measure.title} ({heat_map.measure.unit})",
            "y_min": heat_map.low,
            "y_step": heat_map.step,
            "cells": heat_map.cells,
            "max": max(max(row) for row in heat_map.cells),
        }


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


VALUE_DECIMALS = 4  # of the values sent


class TripDataPresenter:
    """Writes every sample of the curves as small numbers, which compress well.

    Each number is the step from the one before, the first one from 0: `t` in milliseconds since `t0`, `v` in units of
    the `p`-th decimal.
    """

    def present(self, data: TripData) -> dict[str, object]:
        """The trip, its curves and the names of its signals."""
        t0 = data.trip.start
        return {
            "session": data.trip.to_json(),
            "t0": t0,
            "signals": {name: self._curve(curve, t0) for name, curve in data.series.samples.items()},
            "catalog": {name: entry.to_json() for name, entry in data.catalog.items()},
        }

    def _curve(self, curve: Curve, t0: float) -> dict[str, object]:
        times, raw = curve
        values = [round(value, VALUE_DECIMALS) for value in raw]
        digits = next(p for p in range(VALUE_DECIMALS + 1) if all(round(value, p) == value for value in values))
        return {
            "t": self._steps([round((t - t0) * 1000) for t in times]),
            "p": digits,
            "v": self._steps([round(value * 10**digits) for value in values]),
        }

    @staticmethod
    def _steps(numbers: list[int]) -> list[int]:
        return [after - before for before, after in pairwise(chain((0,), numbers))]


class TripEventsPresenter:
    """Writes the events of a trip and, per signal, how it was recorded."""

    def present(self, events: TripEvents) -> dict[str, object]:
        """Everything the Diagnostics tab shows."""
        diagnostics = events.diagnostics
        return {
            "counts": diagnostics.counts,
            "signals": [self._signal(events, rate) for rate in diagnostics.rates],
            "events": [vars(event) for event in diagnostics.events],
        }

    @staticmethod
    def _signal(events: TripEvents, rate: SignalRate) -> dict[str, object]:
        entry = events.catalog.get(rate.name)
        named = entry.to_json() if entry else {"name": rate.name, "label": rate.name, "unit": "", "status": ""}
        misses = events.diagnostics.misses.get(rate.name, 0)
        return {**named, "samples": rate.samples, "rate": rate.rate, "misses": misses}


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
