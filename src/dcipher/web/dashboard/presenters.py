"""The results of the actions, in the form the browser reads."""

from itertools import chain, pairwise

from ...application.answers import TripData, TripEvents, TripsOverview, TripStats
from ...domain.analysis.driving import HEAT_RPM_STEP, HISTOGRAMS, HeatMap, band_labels
from ...domain.analysis.measure_catalog import MEASURE_BY_ID
from ...domain.analysis.series import Curve
from ...domain.analysis.span import MeasureRow
from ...domain.analysis.statistics import Extreme
from ...domain.analysis.totals import SUMMED_KPIS, AllTrips, MeasureTotal, TripTotals
from ...domain.trips import SignalRate, TripDescription


def present_bands(measure_id: str, counts: list[int]) -> dict[str, object]:
    """The time spent per band of one measure: label and share of the total, and what is needed to display them."""
    title, _ = HISTOGRAMS[measure_id]
    measure = MEASURE_BY_ID[measure_id]
    total = sum(counts) or 1
    return {
        "title": title,
        "unit": measure.unit,
        "type": measure.kind,
        "bands": [
            {"label": label, "seconds": seconds, "share": seconds / total}
            for label, seconds in zip(band_labels(measure_id), counts, strict=True)
        ],
    }


def present_heat_map(heat_map: HeatMap) -> dict[str, object]:
    """An engine map with its axes."""
    return {
        "x_step": HEAT_RPM_STEP,
        "x_label": "Engine speed (rpm)",
        "y_label": f"{heat_map.measure.title} ({heat_map.measure.unit})",
        "y_min": heat_map.low,
        "y_step": heat_map.step,
        "cells": heat_map.cells,
        "max": max(max(row) for row in heat_map.cells),
    }


def present_stats(stats: TripStats) -> dict[str, object]:
    """The Statistics page; times in seconds since the start of the trip, like those of its curves."""
    return {
        "kpis": vars(stats.indicators),
        "phases": stats.phases,
        "speed_hist": stats.speed_profile,
        "gg": None if stats.gg_cloud is None else vars(stats.gg_cloud),
        "table": [present_row(row, stats.t0) for row in stats.table],
        "histograms": {ident: present_bands(ident, counts) for ident, counts in stats.band_counts.items()},
        "heatmap": None if stats.heat_map is None else present_heat_map(stats.heat_map),
        "from": stats.start - stats.t0,
        "to": stats.end - stats.t0,
    }


def present_row(row: MeasureRow, t0: float) -> dict[str, object]:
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


def present_data(data: TripData) -> dict[str, object]:
    """The trip, every sample of its curves and the names of its signals."""
    t0 = data.trip.start
    return {
        "session": data.trip.to_json(),
        "t0": t0,
        "signals": {name: present_curve(curve, t0) for name, curve in data.series.samples.items()},
        "catalog": {name: entry.to_json() for name, entry in data.catalog.items()},
    }


def present_curve(curve: Curve, t0: float) -> dict[str, object]:
    """A curve as small numbers, which compress well.

    Each number is the step from the one before, the first one from 0: `t` in milliseconds since `t0`, `v` in units of
    the `p`-th decimal.
    """
    times, raw = curve
    values = [round(value, VALUE_DECIMALS) for value in raw]
    digits = next(p for p in range(VALUE_DECIMALS + 1) if all(round(value, p) == value for value in values))
    return {
        "t": _steps([round((t - t0) * 1000) for t in times]),
        "p": digits,
        "v": _steps([round(value * 10**digits) for value in values]),
    }


def _steps(numbers: list[int]) -> list[int]:
    return [after - before for before, after in pairwise(chain((0,), numbers))]


def present_events(events: TripEvents) -> dict[str, object]:
    """The Diagnostics tab: the events of a trip and, per signal, how it was recorded."""
    diagnostics = events.diagnostics
    return {
        "counts": diagnostics.counts,
        "signals": [_recording(events, rate) for rate in diagnostics.rates],
        "events": [vars(event) for event in diagnostics.events],
    }


def _recording(events: TripEvents, rate: SignalRate) -> dict[str, object]:
    entry = events.catalog.get(rate.name)
    named = entry.to_json() if entry else {"name": rate.name, "label": rate.name, "unit": "", "status": ""}
    misses = events.diagnostics.misses.get(rate.name, 0)
    return {**named, "samples": rate.samples, "rate": rate.rate, "misses": misses}


def present_all_trips(overview: TripsOverview) -> dict[str, object]:
    """The All trips page: the totals, one line per trip and one line per measure."""
    total = overview.total
    return {
        "totals": _summed(total),
        "trips": [_trip_line(trip, totals) for trip, totals in total.trips],
        "histograms": {
            ident: {**present_bands(ident, counts), "trips": total.band_trips[ident]}
            for ident, counts in total.bands.items()
        },
        "heatmap": _summed_heat_map(total),
        "table": [_measure_line(measure, overview.statuses) for measure in total.measures()],
        "speed_hist": total.speed_profile(),
    }


def _summed(total: AllTrips) -> dict[str, object]:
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


def _trip_line(trip: TripDescription, totals: TripTotals) -> dict[str, object]:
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


def _summed_heat_map(total: AllTrips) -> dict[str, object] | None:
    found = total.heat_map()
    if found is None:
        return None
    heat_map, trips = found
    return {**present_heat_map(heat_map), "trips": trips}


def _measure_line(total: MeasureTotal, statuses: dict[str, str]) -> dict[str, object]:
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
        **_extreme("min", low),
        **_extreme("max", high),
    }


def _extreme(name: str, extreme: Extreme) -> dict[str, object]:
    return {name: extreme.value, f"{name}_trip": extreme.trip, f"{name}_t": extreme.t}
