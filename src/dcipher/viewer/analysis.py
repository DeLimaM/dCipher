"""Indicators of a trip, and their total over all trips.

A `Span` is a trip, or a part of one, seen through its 1 Hz grid. Each trip is summarised once (`TripTotals`), the
summaries add up (`AllTrips`) without rereading the measures.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cached_property
from itertools import pairwise
from typing import Any

from .distributions import (
    ENGINE_RUNNING_RPM,
    HEAT_MEASURES,
    HISTOGRAMS,
    Bands,
    Column,
    EngineMap,
    GGCloud,
    SpeedProfile,
)
from .fuelcounter import CounterRate
from .measures import COUNTER_ML_PER_COUNT, MEASURE_BY_ID, MEASURES, RATE_SIGNAL
from .timeseries import TripSeries, ValueBins

MOVING_KMH = 1.0
STOP_MIN_S = 5


CUT_MIN_RPM = 900.0  # fuel cut-off: engine driven above idle


# Over all trips, percentiles are read from an additive histogram: each trip counts its time per cell of this
# width (unit of the measure), the total adds the cells. Precision: half a cell.
PERCENTILE_STEP = {
    "speed": 1.0,
    "rpm": 25.0,
    "power": 1.0,
    "torque": 2.0,
    "pedal": 1.0,
    "load": 1.0,
    "brake": 1.0,
    "boost": 0.01,
    "boost_sp": 0.01,
    "rail": 10.0,
    "baro": 0.005,
    "maf": 1.0,
    "fuel_lh": 0.1,
    "fuel_l100": 0.5,
    "fuel_qty": 0.5,
    "coolant": 1.0,
    "intake": 1.0,
    "ambient": 1.0,
    "battery": 0.05,
    "odometer": 1.0,
    "soot": 0.05,
    "lat_g": 0.01,
    "long_g": 0.01,
}


MIN_DISTANCE_FOR_L100_KM = 0.2


# Renault 2-bit switch: 1 = released, 2 = pressed; 0 and 3 (unavailable, invalid) are dropped.
SWITCH_OFF, SWITCH_ON = 1, 2


SUMMED_KPIS = ("duration_s", "moving_s", "running_s", "idle_s", "cut_s", "distance_km")


def percentile_step(measure: dict[str, Any]) -> float:
    """Width of the cells a measure is counted in: PERCENTILE_STEP, otherwise its last displayed digit."""
    return PERCENTILE_STEP.get(measure["id"], 10.0 ** -measure["digits"])


class Span:
    """A trip between two instants: its indicators, its phases, its distributions."""

    def __init__(self, series: TripSeries, start: float, end: float) -> None:
        self.series = series
        self.start = start
        self.end = end
        self.seconds = max(int(end - start), 0)

    # ------------------------------------------------------------------- columns ----

    def _signal(self, name: str) -> Column:
        return self.series.signal_column(name, self.start, self.seconds)

    def _measure(self, measure_id: str) -> Column:
        return self.series.measure_column(measure_id, self.start, self.seconds)

    @cached_property
    def _speed(self) -> Column:
        return self._signal("speed_can")

    @cached_property
    def _rpm(self) -> Column:
        return self._signal("rpm_can")

    @cached_property
    def band_columns(self) -> dict[str, Column]:
        """The measures of HISTOGRAMS."""
        return {key: self._measure(key) for key in HISTOGRAMS}

    # -------------------------------------------------------------------- phases ----

    @cached_property
    def _phase_of_second(self) -> list[str]:
        """What the car does during each second: the order of the tests is the priority."""
        rates, quantities, loads = (self._signal(name) for name in (RATE_SIGNAL, "fuel_qty_mg", "load"))
        phases = []
        for speed, rpm, rate, quantity, load in zip(self._speed, self._rpm, rates, quantities, loads, strict=True):
            if self._in_cut(rpm, rate, quantity, load):
                phases.append("cut")
            elif speed is not None and speed >= MOVING_KMH:
                phases.append("moving")
            elif speed is None or rpm is None:
                phases.append("none")
            else:
                phases.append("idle" if rpm >= ENGINE_RUNNING_RPM else "off")
        return phases

    @staticmethod
    def _in_cut(rpm: float | None, rate: float | None, quantity: float | None, load: float | None) -> bool:
        """Fuel cut-off: engine driven above idle with nothing injected: the fuel counter still, or else no injected
        quantity (older trips that polled it), or else no load."""
        if rpm is None or rpm < CUT_MIN_RPM:
            return False
        if rate is not None:
            return rate <= 0
        if quantity is not None:
            return quantity <= 0
        return load is not None and load <= 1

    def phases(self) -> list[list[Any]]:
        """Runs of the same phase, `[offset_s, length_s, phase]`, offsets from the start: the trip bar code."""
        runs: list[list[Any]] = []
        for k, phase in enumerate(self._phase_of_second):
            if runs and runs[-1][2] == phase:
                runs[-1][1] += 1
            else:
                runs.append([k, 1, phase])
        return runs

    # ---------------------------------------------------------------- indicators ----

    def _idling(self) -> Iterator[bool]:
        """For each second: standing still with the engine running."""
        for speed, rpm in zip(self._speed, self._rpm, strict=True):
            yield speed is not None and rpm is not None and speed < MOVING_KMH and rpm >= ENGINE_RUNNING_RPM

    def _stops(self) -> int:
        """Number of stops after moving.

        A stop lasts at least STOP_MIN_S: shorter dips below MOVING_KMH are creeping in traffic.
        """
        stops = still = 0
        moved = False
        for speed in self._speed:
            if speed is None:
                still = 0
            elif speed >= MOVING_KMH:
                moved, still = True, 0
            else:
                still += 1
                if still == STOP_MIN_S and moved:
                    stops += 1
                    moved = False
        return stops

    def _longest_idle(self) -> int:
        longest = run = 0
        for idling in self._idling():
            run = run + 1 if idling else 0
            longest = max(longest, run)
        return longest

    def _switch(self, name: str) -> tuple[list[float], list[float]]:
        """The known states of a switch, unavailable and invalid ones aside."""
        kept = [(t, v) for t, v in zip(*self.series.samples[name], strict=True) if v in (SWITCH_OFF, SWITCH_ON)]
        return [t for t, _ in kept], [v for _, v in kept]

    def switch_presses(self, name: str) -> int | None:
        """Released-to-pressed transitions, None without the signal.

        An on-change switch is sent only when it moves: its state at the start is the last value before.
        """
        if name not in self.series.samples:
            return None
        kept = [(t, v) for t, v in zip(*self._switch(name), strict=True) if t <= self.end]
        first = next((k for k, (t, _) in enumerate(kept) if t >= self.start), len(kept))
        values = [v for _, v in kept[max(first - 1, 0) :]]
        return sum(1 for a, b in pairwise(values) if a == SWITCH_OFF and b == SWITCH_ON)

    def _pressed_s(self, name: str) -> int | None:
        if name not in self.series.samples:
            return None
        held = self.series.hold(*self._switch(name), self.start, self.seconds, cap=self.series.cap(name))
        return sum(1 for v in held if v == SWITCH_ON)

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
            return counts * COUNTER_ML_PER_COUNT / 1000, "counter"
        injected = [v for v in self._signal("fuel_inj_lh") if v is not None]
        return (sum(injected) / 3600, "injection") if injected else (None, None)

    def kpis(self) -> dict[str, Any]:
        """Summary of the span."""
        distance = sum(v for v in self._speed if v is not None) / 3600
        moving = sum(1 for v in self._speed if v is not None and v >= MOVING_KMH)
        counts = self._counts()
        fuel, fuel_source = self._fuel(counts)
        eco = [v for v in self._signal("eco_mode") if v is not None]
        return {
            "duration_s": self.seconds,
            "moving_s": moving,
            "running_s": sum(1 for v in self._rpm if v is not None and v >= ENGINE_RUNNING_RPM),
            "idle_s": sum(self._idling()),
            "cut_s": self._phase_of_second.count("cut"),
            "distance_km": distance,
            "avg_speed_moving": distance / (moving / 3600) if moving else None,
            "fuel_calc_l": fuel,
            "fuel_source": fuel_source,
            "l100_calc": 100 * fuel / distance if fuel and distance >= MIN_DISTANCE_FOR_L100_KM else None,
            "counter_counts": counts,
            "trip_km_delta": self._change("trip_km"),
            "trip_fuel_delta": self._change("trip_fuel_l"),
            "eco_share": sum(1 for v in eco if v == 1) / len(eco) if eco else None,
            "eco_known_s": len(eco),
            "stops": self._stops(),
            "longest_idle_s": self._longest_idle(),
            "clutch_presses": self.switch_presses("clutch_full"),
            "clutch_s": self._pressed_s("clutch_full"),
            "reverse_count": self.switch_presses("reverse_gear"),
        }

    # ------------------------------------------------------------- distributions ----

    def histograms(self) -> dict[str, dict[str, Any]]:
        """Time per band of each measure of HISTOGRAMS."""
        return {key: (bands := Bands(key)).histogram(bands.count(c)) for key, c in self.band_columns.items()}

    def heatmap(self) -> dict[str, Any] | None:
        """The engine map, None without any of its quantities."""
        engine_map = EngineMap.of(self.series)
        if engine_map is None:
            return None
        return engine_map.of_trip(self.band_columns["rpm"], self.map_column(engine_map))

    def map_column(self, engine_map: EngineMap) -> Column:
        """The quantity an engine map has on its vertical axis."""
        return self.band_columns.get(engine_map.measure_id) or self._measure(engine_map.measure_id)

    def speed_profile(self) -> list[float]:
        """The continuous speed histogram."""
        return SpeedProfile.of_trip(self.band_columns["speed"])

    def gg_cloud(self) -> dict[str, Any] | None:
        """The g-g diagram."""
        return GGCloud.of(self._measure("lat_g"), self._measure("long_g"))

    def table(self, catalog: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
        """Statistics of each measure."""
        return self.series.measure_rows(catalog, self.start, self.end)


@dataclass
class TripTotals:
    """What, from a whole trip, adds up with the others: indicators, time per band, map, moments of each measure."""

    kpis: dict[str, Any]
    bands: dict[str, list[int]]
    coolant_start: float | None
    heat_y: str | None
    heat: dict[tuple[int, int], int]
    measures: dict[str, dict[str, Any]]  # `bins`: ValueBins

    @classmethod
    def of(cls, span: Span) -> TripTotals:
        """The summary of a whole trip."""
        engine_map = EngineMap.of(span.series)
        cells = {}
        if engine_map is not None:
            cells = engine_map.fine_cells(span.band_columns["rpm"], span.map_column(engine_map))
        return cls(
            kpis=span.kpis(),
            bands={key: Bands(key).count(column) for key, column in span.band_columns.items()},
            coolant_start=span.series.first("coolant"),
            heat_y=engine_map.measure_id if engine_map else None,
            heat=cells,
            measures={row["id"]: cls._moments(span, row) for row in span.table({})},
        )

    @staticmethod
    def _moments(span: Span, row: dict[str, Any]) -> dict[str, Any]:
        """One measure: what its mean, deviation, extremes and percentiles need to add up."""
        series, measure = span.series, MEASURE_BY_ID[row["id"]]
        source = next(src for src in measure["sources"] if src["s"] == row["name"])
        ts, vs = series.of_source(source)
        low = min(range(len(vs)), key=vs.__getitem__)  # whole trip: the extremes cover the whole series
        high = max(range(len(vs)), key=vs.__getitem__)
        pairs, _ = series.held(ts, vs, span.start, span.end, series.cap(row["name"]))
        scaled = [(series.scaled(measure, source, v), d) for v, d in pairs]
        return {
            "source": row["name"],
            "covered_s": row["covered_s"],
            "mean": row["mean"],
            "stddev": row["stddev"],
            "min": series.scaled(measure, source, vs[low]),
            "min_ts": ts[low],
            "max": series.scaled(measure, source, vs[high]),
            "max_ts": ts[high],
            "bins": ValueBins.of(scaled, percentile_step(measure)),
        }

    def to_json(self) -> dict[str, Any]:
        """A JSON-safe shape: map cells and value bins as lists (their keys are not strings)."""
        return {
            **vars(self),
            "heat": [[x, y, n] for (x, y), n in self.heat.items()],
            "measures": {
                ident: {**m, "bins": [[key, seconds] for key, seconds in m["bins"].cells.items()]}
                for ident, m in self.measures.items()
            },
        }

    @classmethod
    def from_json(cls, stored: dict[str, Any]) -> TripTotals:
        """Inverse of `to_json`."""
        measures = {
            ident: {**m, "bins": ValueBins(percentile_step(MEASURE_BY_ID[ident]), dict(m["bins"]))}
            for ident, m in stored["measures"].items()
        }
        return cls(**{**stored, "heat": {(x, y): n for x, y, n in stored["heat"]}, "measures": measures})


class MeasureTotal:
    """One measure over all trips: time-weighted moments, cells, extremes and the trip where they happened."""

    def __init__(self, measure: dict[str, Any]) -> None:
        self.measure = measure
        self.trips = 0
        self.covered = self.sum = self.squares = 0.0
        self.sources: list[str] = []
        self.bins = ValueBins(percentile_step(measure))
        self.low: dict[str, Any] = {}
        self.high: dict[str, Any] = {}

    def add(self, trip_id: str, t0: float, m: dict[str, Any]) -> None:
        """Adds the moments of one trip."""
        self.trips += 1
        self.bins.add(m["bins"])
        self.covered += m["covered_s"]
        self.sum += m["covered_s"] * m["mean"]
        self.squares += m["covered_s"] * (m["stddev"] ** 2 + m["mean"] ** 2)
        if m["source"] not in self.sources:
            self.sources.append(m["source"])
        # Rounded like the times of a trip's series: the page finds exactly the sample of the extreme.
        if not self.low or m["min"] < self.low["min"]:
            self.low = {"min": m["min"], "min_trip": trip_id, "min_t": round(m["min_ts"] - t0, 3)}
        if not self.high or m["max"] > self.high["max"]:
            self.high = {"max": m["max"], "max_trip": trip_id, "max_t": round(m["max_ts"] - t0, 3)}

    def row(self, statuses: dict[str, str]) -> dict[str, Any]:
        """The measure's line in the All trips table."""
        mean = self.sum / self.covered if self.covered else None
        low, high = self.low["min"], self.high["max"]
        return {
            "id": self.measure["id"],
            "label": self.measure["title"],
            "unit": self.measure["unit"],
            "type": self.measure["type"],
            "digits": self.measure["digits"],
            "status": next((statuses[s] for s in self.sources if statuses.get(s)), ""),
            "trips": self.trips,
            "covered_s": round(self.covered, 1),
            "mean": mean,
            "stddev": math.sqrt(max(self.squares / self.covered - mean**2, 0.0)) if mean is not None else None,
            "p05": self.bins.quantile(0.05, low, high),
            "median": self.bins.quantile(0.5, low, high),
            "p95": self.bins.quantile(0.95, low, high),
            "shape": self.bins.shape(low, high),
            **self.low,
            **self.high,
        }


class AllTrips:
    """The All trips page: sums, time-weighted averages, extremes and the trip where they happened.

    Average consumption only covers trips whose fuel is known: litres and kilometres of those.
    """

    def __init__(self) -> None:
        self.sums = dict.fromkeys(SUMMED_KPIS, 0.0)
        self.fuel_l = self.fuel_km = self.eco_s = self.eco_on = 0.0
        self.fuel_sources: dict[str, int] = {}
        self.bands = {key: [0] * (len(edges) - 1) for key, (_, edges) in HISTOGRAMS.items()}
        self.band_trips = dict.fromkeys(HISTOGRAMS, 0)
        self.heat: dict[str, dict[tuple[int, int], int]] = {key: {} for key in HEAT_MEASURES}
        self.heat_trips = dict.fromkeys(HEAT_MEASURES, 0)
        self.measures: dict[str, MeasureTotal] = {}
        self.rows: list[dict[str, Any]] = []

    def add(self, info: dict[str, Any], trip: TripTotals) -> None:
        """Adds one trip: its description and its summary."""
        self._add_kpis(trip.kpis)
        for key, counts in trip.bands.items():
            self.bands[key] = [a + b for a, b in zip(self.bands[key], counts, strict=True)]
            self.band_trips[key] += any(counts)
        if trip.heat_y is not None and trip.heat:
            self.heat_trips[trip.heat_y] += 1
            cells = self.heat[trip.heat_y]
            for cell, seconds in trip.heat.items():
                cells[cell] = cells.get(cell, 0) + seconds
        for ident, moments in trip.measures.items():
            total = self.measures.setdefault(ident, MeasureTotal(MEASURE_BY_ID[ident]))
            total.add(info["id"], info["t0"] or 0.0, moments)
        self.rows.append(self._row(info, trip))

    def _add_kpis(self, k: dict[str, Any]) -> None:
        for key in SUMMED_KPIS:
            self.sums[key] += k[key]
        if k["fuel_calc_l"] is not None:
            self.fuel_l += k["fuel_calc_l"]
            self.fuel_km += k["distance_km"]
            self.fuel_sources[k["fuel_source"]] = self.fuel_sources.get(k["fuel_source"], 0) + 1
        if k["eco_share"] is not None:
            self.eco_s += k["eco_known_s"]
            self.eco_on += k["eco_share"] * k["eco_known_s"]

    @staticmethod
    def _row(info: dict[str, Any], trip: TripTotals) -> dict[str, Any]:
        k = trip.kpis
        return {
            "id": info["id"],
            "started": info["started"],
            "t0": info["t0"],
            **{key: k[key] for key in SUMMED_KPIS},
            "fuel_l": k["fuel_calc_l"],
            "l100": k["l100_calc"],
            "eco_share": k["eco_share"],
            "eco_known_s": k["eco_known_s"],
            "top_speed": trip.measures.get("speed", {}).get("max"),
            "coolant_start": trip.coolant_start,
        }

    def _totals(self) -> dict[str, Any]:
        distance, moving = self.sums["distance_km"], self.sums["moving_s"]
        consumption = self.fuel_l and self.fuel_km >= MIN_DISTANCE_FOR_L100_KM
        return {
            "trips": len(self.rows),
            **self.sums,
            "avg_speed_moving": distance / (moving / 3600) if moving else None,
            "fuel_l": self.fuel_l if self.fuel_sources else None,
            "fuel_km": self.fuel_km,
            "fuel_sources": self.fuel_sources,
            "l100": 100 * self.fuel_l / self.fuel_km if consumption else None,
            "eco_share": self.eco_on / self.eco_s if self.eco_s else None,
        }

    def _heatmap(self) -> dict[str, Any] | None:
        """A single quantity on the vertical axis: the one with the most trips, torque first on a tie."""
        ident = max(HEAT_MEASURES, key=lambda m: (self.heat_trips[m], -HEAT_MEASURES.index(m)))
        heat = EngineMap(ident).of_cells(self.heat[ident])
        return None if heat is None else {**heat, "trips": self.heat_trips[ident]}

    def summary(self, statuses: dict[str, str]) -> dict[str, Any]:
        """What the page displays; `statuses` of the signals, as they are now."""
        return {
            "totals": self._totals(),
            "trips": self.rows,
            "histograms": {
                key: {**Bands(key).histogram(counts), "trips": self.band_trips[key]}
                for key, counts in self.bands.items()
            },
            "heatmap": self._heatmap(),
            "table": [self.measures[m["id"]].row(statuses) for m in MEASURES if m["id"] in self.measures],
            "speed_hist": SpeedProfile.of_bins(self.measures["speed"].bins) if "speed" in self.measures else [],
        }
