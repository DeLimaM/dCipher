# Package `domain/analysis`

Measures, statistics of a trip, totals of all of them.

```mermaid
%% uml packages TB: domain/analysis
flowchart TB
    domain_analysis["«package»<br/><b>domain::analysis</b>"]
    domain_trips["«package»<br/><b>domain::trips</b>"]
    domain_analysis -. «import» .-> domain_trips
```

## One trip, or a part of it

```mermaid
%% uml classes TB: Span TripSeries TripIndicators domain/analysis/series.py | domain/analysis/driving.py
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class Span {
        +start: float
        +end: float
        +phases: list[str]
        +band_columns: dict[str, Column]
        +indicators() TripIndicators
        +band_counts() dict[str, list[int]]
        +heat_map() HeatMap | None
        +map_column(measure: Measure) Column
        +speed_profile() list[float]
        +gg_cloud() GGCloud | None
        +table(statuses) list[MeasureRow]
    }
    class TripSeries {
        +samples: Samples
        +on_change: frozenset[str]
        +cap(signal: str) float
        +of_source(source: MeasureSource) Curve
        +source_of(measure) MeasureSource | None
        +first(measure: Measure) float | None
        +signal_column(name, start, seconds) Column
        +measure_column(measure, start, seconds) Column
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
    class domain_analysis_series["analysis::series"] {
        <<module>>
        +empty_curve() tuple[array[float], array[float]]
        +broadcast_among(signals) frozenset[str]
        +hold(ts, vs, start, n, step, cap) Column
    }
    class domain_analysis_driving["analysis::driving"] {
        <<module>>
    }
    Span --> "1" TripSeries : +series
    Span ..> TripIndicators : «create»
    Span ..> domain_analysis_driving : «use»
    TripSeries ..> domain_analysis_series : «use»
    domain_analysis_driving ..> domain_analysis_series : «use»
```

## How it was driven

```mermaid
%% uml classes TB: domain/analysis/driving.py PhaseRun HeatMap GGCloud | Measure ValueBins
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class domain_analysis_driving["analysis::driving"] {
        <<module>>
        +heat_measure(series) Measure | None
        +heat_map(measure, rpm, values) HeatMap | None
        +fine_cells(measure, rpm, values) Cells
        +heat_map_of_cells(measure, cells) HeatMap | None
        +distance_km(speed: Column) float
        +moving_s(speed: Column) int
        +running_s(rpm: Column) int
        +idle_runs(speed, rpm) list[int]
        +stop_count(speed: Column) int
        +trip_phases(speed, rpm, rate, quantity, load) list[str]
        +phase_runs(phases) list[PhaseRun]
        +press_count(series, switch, start, end) int | None
        +pressed_s(series, switch, start, seconds) int | None
        +speed_profile(column: Column) list[float]
        +speed_profile_of_bins(bins) list[float]
        +band_seconds(measure_id, column) list[int]
        +band_labels(measure_id: str) list[str]
    }
    class PhaseRun {
        +offset_s: int
        +length_s: int
        +phase: str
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
    class Measure
    class ValueBins
    domain_analysis_driving ..> PhaseRun : «create»
    domain_analysis_driving ..> HeatMap : «create»
    domain_analysis_driving ..> ValueBins : «use»
    HeatMap --> "1" Measure : +measure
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
%% uml classes LR: ValueStats HeldValues ValueBins domain/analysis/statistics.py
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
    class ValueBins {
        +step: float
        +of(pairs, step) ValueBins$
        +add(other: ValueBins)
        +quantile(q, low, high) float | None
        +shape(low: float, high: float) list[float]
    }
    class domain_analysis_statistics["analysis::statistics"] {
        <<module>>
        +bin_step(measure: Measure) float
    }
    ValueStats ..> HeldValues : «use»
    ValueBins ..> HeldValues : «create»
```

## Fuel

```mermaid
%% uml classes LR: domain/analysis/fuel.py CounterFlow CounterRate
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class domain_analysis_fuel["analysis::fuel"] {
        <<module>>
        +counter_total(values: list[float]) float
        +counter_series(rows) Samples
    }
    class CounterFlow {
        +feed(ts, name, value) list[tuple[str, float, float]]
    }
    class CounterRate {
        +feed(ts, value) list[tuple[float, float]]
    }
    domain_analysis_fuel ..> CounterFlow : «create»
    CounterFlow *--> "1" CounterRate : -rate
```

## All trips

```mermaid
%% uml classes TB: AllTrips TripTotals MeasureMoments MeasureTotal Extreme | ValueBins TripIndicators HeldValues domain/analysis/driving.py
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
    class TripIndicators
    class HeldValues
    class domain_analysis_driving["analysis::driving"] {
        <<module>>
    }
    AllTrips --> "*" TripTotals : +trips
    AllTrips --> "*" MeasureTotal : -measures
    AllTrips ..> domain_analysis_driving : «use»
    TripTotals --> "*" MeasureMoments : +measures
    TripTotals --> "1" TripIndicators : +kpis
    TripTotals ..> domain_analysis_driving : «use»
    MeasureMoments --> "1" ValueBins : +bins
    MeasureMoments ..> HeldValues : «use»
    MeasureTotal *--> "1" Extreme : +low
    MeasureTotal *--> "1" Extreme : +high
    MeasureTotal *--> "1" ValueBins : +bins
```
