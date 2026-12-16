"""The sum of all trips."""

from ..trip.trip_description import TripDescription
from .bands import HISTOGRAMS
from .engine_map import HEAT_MEASURES, Cells, EngineMap
from .heat_map import HeatMap
from .measure_catalog import MEASURE_BY_ID, MEASURES
from .measure_total import MeasureTotal
from .span import MIN_DISTANCE_FOR_L100_KM
from .speed_profile import SpeedProfile
from .trip_indicators import TripIndicators
from .trip_totals import TripTotals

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
        heat = EngineMap(ident).of_cells(self._heat[ident])
        return None if heat is None else (heat, self._heat_trips[ident])

    def measures(self) -> list[MeasureTotal]:
        """The measures met, in the order of the catalogue."""
        return [self._measures[measure.id] for measure in MEASURES if measure.id in self._measures]

    def speed_profile(self) -> list[float]:
        """The continuous speed histogram."""
        return SpeedProfile.of_bins(self._measures["speed"].bins) if "speed" in self._measures else []
