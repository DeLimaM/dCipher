"""A trip between two instants."""

from collections.abc import Mapping
from dataclasses import dataclass
from functools import cached_property

from .driving import (
    CUT,
    HISTOGRAMS,
    GGCloud,
    HeatMap,
    band_seconds,
    distance_km,
    heat_map,
    heat_measure,
    idle_runs,
    moving_s,
    press_count,
    pressed_s,
    running_s,
    speed_profile,
    stop_count,
    trip_phases,
)
from .fuel import ML_PER_COUNT, RATE_SIGNAL, counter_total
from .measure_catalog import MEASURE_BY_ID, MEASURES
from .measures import Measure
from .series import Column, TripSeries
from .statistics import ValueStats


@dataclass(frozen=True)
class TripIndicators:
    """Durations in seconds, distances in km, fuel in litres; None when the trip does not say."""

    duration_s: int
    moving_s: int
    running_s: int
    idle_s: int
    cut_s: int
    distance_km: float
    avg_speed_moving: float | None
    fuel_calc_l: float | None
    fuel_source: str | None  # the 66A counter, or the injected quantity
    l100_calc: float | None
    counter_counts: float | None
    trip_km_delta: float | None  # the car's own trip computer
    trip_fuel_delta: float | None
    eco_share: float | None
    eco_known_s: int
    stops: int
    longest_idle_s: int
    clutch_presses: int | None
    clutch_s: int | None
    reverse_count: int | None


MIN_DISTANCE_FOR_L100_KM = 0.2


@dataclass(frozen=True)
class MeasureRow:
    """The statistics of a measure, in its unit, the signal that gave it and the status of that signal."""

    measure: Measure
    signal: str
    status: str
    stats: ValueStats


class Span:
    """A trip, or a part of one, seen through its 1 Hz grid: its indicators, its phases, its distributions."""

    def __init__(self, series: TripSeries, start: float, end: float) -> None:
        self.series = series
        self.start = start
        self.end = end
        self.seconds = max(int(end - start), 0)

    @cached_property
    def phases(self) -> list[str]:
        """What the car does, second by second."""
        injection = (self._signal(name) for name in (RATE_SIGNAL, "fuel_qty_mg", "load"))
        return trip_phases(self._speed, self._rpm, *injection)

    @cached_property
    def band_columns(self) -> dict[str, Column]:
        """The measures of HISTOGRAMS, at 1 Hz."""
        return {ident: self._measure(MEASURE_BY_ID[ident]) for ident in HISTOGRAMS}

    def indicators(self) -> TripIndicators:
        """Summary of the span."""
        distance, moving = distance_km(self._speed), moving_s(self._speed)
        idle = idle_runs(self._speed, self._rpm)
        counts = self._counts()
        fuel, fuel_source = self._fuel(counts)
        eco = [v for v in self._signal("eco_mode") if v is not None]
        return TripIndicators(
            duration_s=self.seconds,
            moving_s=moving,
            running_s=running_s(self._rpm),
            idle_s=sum(idle),
            cut_s=self.phases.count(CUT),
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
            stops=stop_count(self._speed),
            longest_idle_s=max(idle, default=0),
            clutch_presses=press_count(self.series, "clutch_full", self.start, self.end),
            clutch_s=pressed_s(self.series, "clutch_full", self.start, self.seconds),
            reverse_count=press_count(self.series, "reverse_gear", self.start, self.end),
        )

    def band_counts(self) -> dict[str, list[int]]:
        """Seconds per band of each measure of HISTOGRAMS."""
        return {ident: band_seconds(ident, column) for ident, column in self.band_columns.items()}

    def heat_map(self) -> HeatMap | None:
        """The engine map, None without any of its quantities."""
        measure = heat_measure(self.series)
        return None if measure is None else heat_map(measure, self.band_columns["rpm"], self.map_column(measure))

    def map_column(self, measure: Measure) -> Column:
        """The quantity on the vertical axis of an engine map."""
        return self.band_columns.get(measure.id) or self._measure(measure)

    def speed_profile(self) -> list[float]:
        """The continuous speed histogram."""
        return speed_profile(self.band_columns["speed"])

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
        return counter_total([v for t, v in zip(ts, vs, strict=True) if self.start <= t <= self.end])

    def _fuel(self, counts: float | None) -> tuple[float | None, str | None]:
        """Litres used and where they come from: the 66A counter, broadcast; the injected quantity for trips without
        it."""
        if counts:
            return counts * ML_PER_COUNT / 1000, "counter"
        injected = [v for v in self._signal("fuel_inj_lh") if v is not None]
        return (sum(injected) / 3600, "injection") if injected else (None, None)
