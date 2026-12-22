# Package `domain/analysis`

Measures, statistics of a trip, totals of all of them.

```mermaid
%% uml packages TB: domain/analysis
flowchart TB
    domain_analysis["«package»<br/><b>domain::analysis</b>"]
    domain_trip["«package»<br/><b>domain::trip</b>"]
    domain_analysis -. «import» .-> domain_trip
```

## One trip, or a part of it

```mermaid
%% uml classes TB: Span TripSeries TripIndicators Movement SwitchPresses TripPhases PhaseRun
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class Span {
        +start: float
        +end: float
        +phases: TripPhases
        +band_columns: dict[str, Column]
        +indicators() TripIndicators
        +band_counts() dict[str, list[int]]
        +heat_map() HeatMap | None
        +map_column(engine_map: EngineMap) Column
        +speed_profile() list[float]
        +gg_cloud() GGCloud | None
        +table(statuses) list[MeasureRow]
    }
    class TripSeries {
        +samples: Samples
        +on_change: frozenset[str]
        +empty_curve() tuple[array[float], array[float]]$
        +on_change_among(signals) frozenset[str]$
        +cap(signal: str) float
        +of_source(source: MeasureSource) Curve
        +source_of(measure) MeasureSource | None
        +first(measure: Measure) float | None
        +signal_column(name, start, seconds) Column
        +measure_column(measure, start, seconds) Column
        +hold(ts, vs, start, n, step, cap) Column$
    }
    class TripIndicators {
        +duration_s: int
        +moving_s: int
        +running_s: int
        +idle_s: int
        +cut_s: int
        +distance_km: float
        +avg_speed_moving: float | None
        +fuel_calc_l: float | None
        +fuel_source: str | None
        +l100_calc: float | None
        +counter_counts: float | None
        +trip_km_delta: float | None
        +trip_fuel_delta: float | None
        +eco_share: float | None
        +eco_known_s: int
        +stops: int
        +longest_idle_s: int
        +clutch_presses: int | None
        +clutch_s: int | None
        +reverse_count: int | None
    }
    class Movement {
        +distance_km() float
        +moving_s() int
        +running_s() int
        +idle_s() int
        +longest_idle_s() int
        +stops() int
    }
    class SwitchPresses {
        +count(start: float, end: float) int | None
        +held_s(start, seconds) int | None
    }
    class TripPhases {
        +cut_s() int
        +runs() list[PhaseRun]
    }
    class PhaseRun {
        +offset_s: int
        +length_s: int
        +phase: str
    }
    Span --> "1" TripSeries : +series
    Span ..> TripIndicators : «create»
    Span ..> Movement : «create»
    Span ..> SwitchPresses : «create»
    Span ..> TripPhases : «create»
    SwitchPresses ..> TripSeries : «use»
    TripPhases ..> PhaseRun : «create»
```

## Its distributions

```mermaid
%% uml classes TB: Bands SpeedProfile EngineMap HeatMap GGCloud ValueBins | Span Measure
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class Bands {
        +count(column: Column) list[int]
        +labels() list[str]
    }
    class SpeedProfile {
        +of_trip(column: Column) list[float]$
        +of_bins(bins: ValueBins) list[float]$
    }
    class EngineMap {
        +of(series: TripSeries) EngineMap | None$
        +of_trip(rpm, values) HeatMap | None
        +fine_cells(rpm, values) Cells
        +of_cells(cells: Cells) HeatMap | None
    }
    class HeatMap {
        +low: float
        +step: float
        +cells: list[list[int]]
    }
    class GGCloud {
        +step: float
        +cells: list[list[int]]
        +p95: float
        +of(lat, long) GGCloud | None$
    }
    class ValueBins {
        +step: float
        +of(pairs, step) ValueBins$
        +step_of(measure: Measure) float$
        +add(other: ValueBins)
        +quantile(q, low, high) float | None
        +shape(low: float, high: float) list[float]
    }
    class Span
    class Measure
    Bands --> "1" Measure : +measure
    SpeedProfile ..> ValueBins : «use»
    EngineMap ..> HeatMap : «create»
    HeatMap --> "1" Measure : +measure
    Span ..> Bands : «create»
    Span ..> SpeedProfile : «use»
    Span ..> EngineMap : «use»
    Span ..> GGCloud : «use»
```

## Measures

```mermaid
%% uml classes TB: Measure MeasureSource MeasureRow | ValueStats
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class Measure {
        +id: str
        +title: str
        +kind: str
        +unit: str
        +digits: int
        +group: str
        +short: str | None
        +form: str | None
        +ref: str | None
        +scale: tuple[float, float] | None
        +clip: bool
        +cap: float | None
        +smooth: bool
        +warn: float | None
        +crit: float | None
        +low: float | None
        +state: bool
        +labels: dict[int, str] | None
        +on: tuple[int, ...] | None
        +of(group, ident, title, kind, unit, digits, signal, factor, form, scale, skip) Measure$
        +state_of(ident, title, signal, labels, on) Measure$
        +scaled(source, value) float
        +to_json() dict[str, object]
    }
    class MeasureSource {
        +signal: str
        +factor: float
        +offset: float
        +valid: tuple[int, ...] | None
        +skip: tuple[int, ...]
        +to_json() dict[str, object]
    }
    class MeasureRow {
        +signal: str
        +status: str
    }
    class ValueStats
    Measure --> "*" MeasureSource : +sources
    MeasureRow --> "1" Measure : +measure
    MeasureRow --> "1" ValueStats : +stats
```

## Statistics of the values

```mermaid
%% uml classes LR: ValueStats HeldValues CounterFlow CounterRate
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class ValueStats {
        +count: int
        +covered_s: float
        +min: float
        +min_ts: float
        +max: float
        +max_ts: float
        +mean: float
        +stddev: float
        +p05: float
        +median: float
        +p95: float
        +shape: list[float]
        +over(ts, vs, start, end, cap) ValueStats | None$
        +scaled(measure, source) ValueStats
    }
    class HeldValues {
        +within(ts, vs, start, end, cap) tuple[HeldValues, range]$
        +mean() float
        +stddev(mean: float) float
        +quantiles() list[float]
        +shape(low, high, slices) list[float]
    }
    class CounterFlow {
        +over(rows) Samples$
        +feed(ts, name, value) list[tuple[str, float, float]]
    }
    class CounterRate {
        +feed(ts, value) list[tuple[float, float]]
        +total(values: list[float]) float$
    }
    ValueStats ..> HeldValues : «use»
    CounterFlow *--> "1" CounterRate : -rate
```

## All trips

```mermaid
%% uml classes TB: AllTrips TripTotals MeasureMoments MeasureTotal Extreme | ValueBins EngineMap SpeedProfile TripIndicators HeldValues
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class AllTrips {
        +fuel_sources: dict[str, int]
        +add(trip, totals)
        +avg_speed_moving() float | None
        +fuel_l() float | None
        +l100() float | None
        +eco_share() float | None
        +heat_map() tuple[HeatMap, int] | None
        +measures() list[MeasureTotal]
        +speed_profile() list[float]
    }
    class TripTotals {
        +bands: dict[str, list[int]]
        +coolant_start: float | None
        +heat_y: str | None
        +heat: Cells
        +of(span: Span) TripTotals$
    }
    class MeasureMoments {
        +source: str
        +covered_s: float
        +mean: float
        +stddev: float
        +min: float
        +min_ts: float
        +max: float
        +max_ts: float
        +of(span, row) MeasureMoments$
    }
    class MeasureTotal {
        +measure: Measure
        +add(trip_id, t0, moments)
        +mean() float | None
        +stddev() float | None
        +status(statuses: Mapping[str, str]) str
    }
    class Extreme {
        +value: float
        +trip: str
        +t: float
    }
    class ValueBins
    class EngineMap
    class SpeedProfile
    class TripIndicators
    class HeldValues
    AllTrips --> "*" TripTotals : +trips
    AllTrips --> "*" MeasureTotal : -measures
    AllTrips ..> EngineMap : «create»
    AllTrips ..> SpeedProfile : «use»
    TripTotals --> "*" MeasureMoments : +measures
    TripTotals ..> EngineMap : «use»
    TripTotals --> "1" TripIndicators : +kpis
    MeasureMoments --> "1" ValueBins : +bins
    MeasureMoments ..> HeldValues : «use»
    MeasureTotal *--> "1" Extreme : +low
    MeasureTotal *--> "1" Extreme : +high
    MeasureTotal *--> "1" ValueBins : +bins
```
