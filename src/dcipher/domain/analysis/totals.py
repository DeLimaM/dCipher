"""The sum of trips: what each one adds, and the All trips page."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

from ..trips import TripDescription
from .driving import (
    HEAT_MEASURES,
    HISTOGRAMS,
    Cells,
    HeatMap,
    fine_cells,
    heat_map_of_cells,
    heat_measure,
    speed_profile_of_bins,
)
from .measure_catalog import MEASURE_BY_ID, MEASURES
from .measures import Measure
from .span import MIN_DISTANCE_FOR_L100_KM, MeasureRow, Span, TripIndicators
from .statistics import Extreme, HeldValues, ValueBins, bin_step


@dataclass(frozen=True)
class MeasureMoments:
    """What the mean, deviation, extremes and percentiles of a measure need to add up from trip to trip."""

    source: str
    covered_s: float
    mean: float
    stddev: float
    min: float
    min_ts: float
    max: float
    max_ts: float
    bins: ValueBins

    @classmethod
    def of(cls, span: Span, row: MeasureRow) -> MeasureMoments:
        """The moments of one line of the table of a whole trip."""
        series, measure = span.series, row.measure
        source = next(source for source in measure.sources if source.signal == row.signal)
        ts, vs = series.of_source(source)
        low, high = min(vs), max(vs)  # whole trip: the extremes cover the whole series
        held, _ = HeldValues.within(ts, vs, span.start, span.end, series.cap(row.signal))
        scaled = ((measure.scaled(source, value), seconds) for value, seconds in held.pairs)
        return cls(
            source=row.signal,
            covered_s=row.stats.covered_s,
            mean=row.stats.mean,
            stddev=row.stats.stddev,
            min=measure.scaled(source, low),
            min_ts=ts[vs.index(low)],
            max=measure.scaled(source, high),
            max_ts=ts[vs.index(high)],
            bins=ValueBins.of(scaled, bin_step(measure)),
        )


class MeasureTotal:
    """Time-weighted moments, cells, extremes and the trip where they happened."""

    def __init__(self, measure: Measure) -> None:
        self.measure = measure
        self.trips = 0
        self.covered_s = 0.0
        self.low = Extreme(math.inf, "", 0.0)
        self.high = Extreme(-math.inf, "", 0.0)
        self.bins = ValueBins(bin_step(measure))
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


@dataclass(frozen=True)
class TripTotals:
    """Indicators, time per band, engine map and moments of each measure of one trip."""

    kpis: TripIndicators
    bands: dict[str, list[int]]
    coolant_start: float | None
    heat_y: str | None  # quantity on the vertical axis of the engine map
    heat: Cells
    measures: dict[str, MeasureMoments]

    @classmethod
    def of(cls, span: Span) -> TripTotals:
        """The summary of a whole trip."""
        measure = heat_measure(span.series)
        cells = {} if measure is None else fine_cells(measure, span.band_columns["rpm"], span.map_column(measure))
        return cls(
            kpis=span.indicators(),
            bands=span.band_counts(),
            coolant_start=span.series.first(MEASURE_BY_ID["coolant"]),
            heat_y=measure.id if measure else None,
            heat=cells,
            measures={row.measure.id: MeasureMoments.of(span, row) for row in span.table({})},
        )


SUMMED_KPIS = ("duration_s", "moving_s", "running_s", "idle_s", "cut_s", "distance_km")


class AllTrips:
    """Sums, time-weighted averages, extremes and the trip where they happened.

    Average consumption only covers trips whose fuel is known: litres and kilometres of those.
    """

    def __init__(self) -> None:
        self.trips: list[tuple[TripDescription, TripTotals]] = []
        self.sums = dict.fromkeys(SUMMED_KPIS, 0.0)
        self.fuel_km = 0.0
        self.fuel_sources: dict[str, int] = {}
        self.bands = {ident: [0] * (len(edges) - 1) for ident, (_, edges) in HISTOGRAMS.items()}
        self.band_trips = dict.fromkeys(HISTOGRAMS, 0)
        self._fuel_l = self._eco_s = self._eco_on = 0.0
        self._heat: dict[str, Cells] = {ident: {} for ident in HEAT_MEASURES}
        self._heat_trips = dict.fromkeys(HEAT_MEASURES, 0)
        self._measures: dict[str, MeasureTotal] = {}

    def add(self, trip: TripDescription, totals: TripTotals) -> None:
        """Adds one trip."""
        self.trips.append((trip, totals))
        self._add_indicators(totals.kpis)
        for ident, counts in totals.bands.items():
            self.bands[ident] = [a + b for a, b in zip(self.bands[ident], counts, strict=True)]
            self.band_trips[ident] += any(counts)
        if totals.heat_y is not None and totals.heat:
            self._heat_trips[totals.heat_y] += 1
            cells = self._heat[totals.heat_y]
            for cell, seconds in totals.heat.items():
                cells[cell] = cells.get(cell, 0) + seconds
        for ident, moments in totals.measures.items():
            self._measures.setdefault(ident, MeasureTotal(MEASURE_BY_ID[ident])).add(trip.id, trip.start, moments)

    def _add_indicators(self, trip: TripIndicators) -> None:
        for name in SUMMED_KPIS:
            self.sums[name] += getattr(trip, name)
        if trip.fuel_calc_l is not None and trip.fuel_source is not None:
            self._fuel_l += trip.fuel_calc_l
            self.fuel_km += trip.distance_km
            self.fuel_sources[trip.fuel_source] = self.fuel_sources.get(trip.fuel_source, 0) + 1
        if trip.eco_share is not None:
            self._eco_s += trip.eco_known_s
            self._eco_on += trip.eco_share * trip.eco_known_s

    def avg_speed_moving(self) -> float | None:
        """Average speed, stops left out."""
        moving = self.sums["moving_s"]
        return self.sums["distance_km"] / (moving / 3600) if moving else None

    def fuel_l(self) -> float | None:
        """Fuel used by the trips that know it."""
        return self._fuel_l if self.fuel_sources else None

    def l100(self) -> float | None:
        """Average consumption of these trips."""
        known = self._fuel_l and self.fuel_km >= MIN_DISTANCE_FOR_L100_KM
        return 100 * self._fuel_l / self.fuel_km if known else None

    def eco_share(self) -> float | None:
        """Share of the time spent in eco mode."""
        return self._eco_on / self._eco_s if self._eco_s else None

    def heat_map(self) -> tuple[HeatMap, int] | None:
        """The engine map and its number of trips. A single quantity on the vertical axis: the one with the most trips,
        torque first on a tie."""
        ident = max(HEAT_MEASURES, key=lambda m: (self._heat_trips[m], -HEAT_MEASURES.index(m)))
        heat = heat_map_of_cells(MEASURE_BY_ID[ident], self._heat[ident])
        return None if heat is None else (heat, self._heat_trips[ident])

    def measures(self) -> list[MeasureTotal]:
        """The measures met, in the order of the catalogue."""
        return [self._measures[measure.id] for measure in MEASURES if measure.id in self._measures]

    def speed_profile(self) -> list[float]:
        """The continuous speed histogram."""
        return speed_profile_of_bins(self._measures["speed"].bins) if "speed" in self._measures else []
