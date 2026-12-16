"""A trip between two instants."""

from collections.abc import Mapping
from functools import cached_property

from .bands import HISTOGRAMS, Bands
from .counter_flow import RATE_SIGNAL
from .counter_rate import ML_PER_COUNT, CounterRate
from .engine_map import EngineMap
from .gg_cloud import GGCloud
from .heat_map import HeatMap
from .measure import Measure
from .measure_catalog import MEASURE_BY_ID, MEASURES
from .measure_row import MeasureRow
from .movement import Movement
from .speed_profile import SpeedProfile
from .switch_presses import SwitchPresses
from .trip_indicators import TripIndicators
from .trip_phases import TripPhases
from .trip_series import Column, TripSeries
from .value_stats import ValueStats

MIN_DISTANCE_FOR_L100_KM = 0.2


class Span:
    """A trip, or a part of one, seen through its 1 Hz grid: its indicators, its phases, its distributions."""

    def __init__(self, series: TripSeries, start: float, end: float) -> None:
        self.series = series
        self.start = start
        self.end = end
        self.seconds = max(int(end - start), 0)

    @cached_property
    def phases(self) -> TripPhases:
        """What the car does, second by second."""
        injection = (self._signal(name) for name in (RATE_SIGNAL, "fuel_qty_mg", "load"))
        return TripPhases(self._speed, self._rpm, *injection)

    @cached_property
    def band_columns(self) -> dict[str, Column]:
        """The measures of HISTOGRAMS, at 1 Hz."""
        return {ident: self._measure(MEASURE_BY_ID[ident]) for ident in HISTOGRAMS}

    def indicators(self) -> TripIndicators:
        """Summary of the span."""
        movement = Movement(self._speed, self._rpm)
        distance, moving = movement.distance_km(), movement.moving_s()
        counts = self._counts()
        fuel, fuel_source = self._fuel(counts)
        eco = [v for v in self._signal("eco_mode") if v is not None]
        clutch, reverse = SwitchPresses(self.series, "clutch_full"), SwitchPresses(self.series, "reverse_gear")
        return TripIndicators(
            duration_s=self.seconds,
            moving_s=moving,
            running_s=movement.running_s(),
            idle_s=movement.idle_s(),
            cut_s=self.phases.cut_s(),
            distance_km=distance,
            avg_speed_moving=distance / (moving / 3600) if moving else None,
            fuel_calc_l=fuel,
            fuel_source=fuel_source,
            l100_calc=100 * fuel / distance if fuel and distance >= MIN_DISTANCE_FOR_L100_KM else None,
            counter_counts=counts,
            trip_km_delta=self._change("trip_km"),
            trip_fuel_delta=self._change("trip_fuel_l"),
            eco_share=sum(1 for v in eco if v == 1) / len(eco) if eco else None,
            eco_known_s=len(eco),
            stops=movement.stops(),
            longest_idle_s=movement.longest_idle_s(),
            clutch_presses=clutch.count(self.start, self.end),
            clutch_s=clutch.held_s(self.start, self.seconds),
            reverse_count=reverse.count(self.start, self.end),
        )

    def band_counts(self) -> dict[str, list[int]]:
        """Seconds per band of each measure of HISTOGRAMS."""
        return {ident: Bands(ident).count(column) for ident, column in self.band_columns.items()}

    def heat_map(self) -> HeatMap | None:
        """The engine map, None without any of its quantities."""
        engine_map = EngineMap.of(self.series)
        if engine_map is None:
            return None
        return engine_map.of_trip(self.band_columns["rpm"], self.map_column(engine_map))

    def map_column(self, engine_map: EngineMap) -> Column:
        """The quantity an engine map has on its vertical axis."""
        return self.band_columns.get(engine_map.measure.id) or self._measure(engine_map.measure)

    def speed_profile(self) -> list[float]:
        """The continuous speed histogram."""
        return SpeedProfile.of_trip(self.band_columns["speed"])

    def gg_cloud(self) -> GGCloud | None:
        """The g-g diagram."""
        return GGCloud.of(self._measure(MEASURE_BY_ID["lat_g"]), self._measure(MEASURE_BY_ID["long_g"]))

    def table(self, statuses: Mapping[str, str]) -> list[MeasureRow]:
        """Statistics of each measure; `statuses` of the signals that have one."""
        rows = []
        for measure in MEASURES:
            source = self.series.source_of(measure)
            if source is None or measure.state:
                continue
            curve, cap = self.series.of_source(source), self.series.cap(source.signal)
            stats = ValueStats.over(*curve, self.start, self.end, cap)
            if stats is not None:
                status = statuses.get(source.signal, "")
                rows.append(MeasureRow(measure, source.signal, status, stats.scaled(measure, source)))
        return rows

    @cached_property
    def _speed(self) -> Column:
        return self._signal("speed_can")

    @cached_property
    def _rpm(self) -> Column:
        return self._signal("rpm_can")

    def _signal(self, name: str) -> Column:
        return self.series.signal_column(name, self.start, self.seconds)

    def _measure(self, measure: Measure) -> Column:
        return self.series.measure_column(measure, self.start, self.seconds)

    def _change(self, name: str) -> float | None:
        known = [v for v in self._signal(name) if v is not None]
        return known[-1] - known[0] if len(known) >= 2 else None

    def _counts(self) -> float | None:
        """Counts of the fuel counter, None without it."""
        ts, vs = self.series.samples.get("fuel_counter", ([], []))
        if not ts:
            return None
        return CounterRate.total([v for t, v in zip(ts, vs, strict=True) if self.start <= t <= self.end])

    def _fuel(self, counts: float | None) -> tuple[float | None, str | None]:
        """Litres used and where they come from: the 66A counter, broadcast; the injected quantity for trips without
        it."""
        if counts:
            return counts * ML_PER_COUNT / 1000, "counter"
        injected = [v for v in self._signal("fuel_inj_lh") if v is not None]
        return (sum(injected) / 3600, "injection") if injected else (None, None)
