# Package `application/answers`

What each page of the dashboard shows, and the answers prepared ahead.

```mermaid
%% uml packages TB: application/answers
flowchart TB
    application_answers["«package»<br/><b>application::answers</b>"]
    domain_analysis["«package»<br/><b>domain::analysis</b>"]
    domain_signals["«package»<br/><b>domain::signals</b>"]
    domain_trips["«package»<br/><b>domain::trips</b>"]
    application_answers -. «import» .-> domain_analysis
    application_answers -. «import» .-> domain_signals
    application_answers -. «import» .-> domain_trips
```

## What a page shows

```mermaid
%% uml classes TB: TripPages AnswerContext application/answers.py | TripDescription Span
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class TripPages {
        +statuses() dict[str, str]
        +context() AnswerContext
        +data(trip: TripDescription) TripData
        +events(trip: TripDescription) TripEvents
        +stats(trip, start, end) TripStats
        +all_trips(trips: TripList) TripsOverview
        +totals(trip: TripDescription) TripTotals
    }
    class AnswerContext {
        +definitions: str
        +statuses: dict[str, str]
        +of_trip(trip, kind) AnswerEntry
        +of_all(trips: TripList) AnswerEntry
    }
    class application_answers["answers"] {
        <<module>>
        +prepare_answers(trips, pages, renderer, cache) int
    }
    class TripDescription["domain::trips::TripDescription"]
    class Span["domain::analysis::Span"]
    TripPages ..> AnswerContext : «create»
    TripPages ..> Span : «create»
    TripPages ..> TripDescription : «use»
    application_answers ..> TripPages : «use»
    application_answers ..> AnswerContext : «use»
    application_answers ..> TripDescription : «use»
```

## What it returns: curves, events

```mermaid
%% uml classes TB: TripData TripEvents | TripSeries TripDiagnostics CatalogEntry
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class TripData {
        +trip: TripDescription
    }
    class TripEvents
    class TripSeries["domain::analysis::TripSeries"]
    class TripDiagnostics["domain::trips::TripDiagnostics"]
    class CatalogEntry["domain::trips::CatalogEntry"]
    TripData --> "1" TripSeries : +series
    TripData --> "*" CatalogEntry : +catalog
    TripEvents --> "1" TripDiagnostics : +diagnostics
    TripEvents --> "*" CatalogEntry : +catalog
```

## What it returns: statistics

```mermaid
%% uml classes TB: TripStats TripsOverview | TripIndicators MeasureRow PhaseRun HeatMap GGCloud AllTrips
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class TripStats {
        +t0: float
        +start: float
        +end: float
        +speed_profile: list[float]
        +band_counts: dict[str, list[int]]
    }
    class TripsOverview {
        +statuses: dict[str, str]
    }
    class TripIndicators["domain::analysis::TripIndicators"]
    class MeasureRow["domain::analysis::MeasureRow"]
    class PhaseRun["domain::analysis::PhaseRun"]
    class HeatMap["domain::analysis::HeatMap"]
    class GGCloud["domain::analysis::GGCloud"]
    class AllTrips["domain::analysis::AllTrips"]
    TripStats --> "1" TripIndicators : +indicators
    TripStats --> "*" MeasureRow : +table
    TripStats --> "*" PhaseRun : +phases
    TripStats --> "0..1" HeatMap : +heat_map
    TripStats --> "0..1" GGCloud : +gg_cloud
    TripsOverview --> "1" AllTrips : +total
```

## What it needs from the outside, and who provides it

```mermaid
%% uml classes LR: TripRepository TotalsRepository AnswerCache AnswerRenderer AnswerEntry RenderedAnswer UnreadableTripError | SqliteTripRepository TotalsStore AnswerStore TripRenderer
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class TripRepository {
        <<interface>>
        +all() TripList
        +files() set[str]
        +series(trip: TripDescription) TripSeries
        +series_once(trip) TripSeries
        +release_series()
        +store_series(trip: TripDescription) bool
        +signals(trip) list[RecordedSignal]
        +diagnostics(trip) TripDiagnostics
    }
    class TotalsRepository {
        <<interface>>
        +find(trip) TripTotals | None
        +save(trip, totals)
        +forget_others(trips: TripList)
    }
    class AnswerCache {
        <<interface>>
        +has(entry: AnswerEntry) bool
        +read(entry) RenderedAnswer | None
        +save(entry, answer) bool
        +keep_only(subjects: set[str])
    }
    class AnswerRenderer {
        <<interface>>
        +of_trip(trip, kind) RenderedAnswer
        +of_all(trips: TripList) RenderedAnswer
    }
    class AnswerEntry {
        +subject: str
        +kind: str
        +key: str
    }
    class RenderedAnswer {
        +etag: str
        +compressed: bytes
    }
    class UnreadableTripError
    class SqliteTripRepository["infrastructure::sessions::SqliteTripRepository"]
    class TotalsStore["infrastructure::tripcache::TotalsStore"]
    class AnswerStore["infrastructure::tripcache::AnswerStore"]
    class TripRenderer["web::dashboard::TripRenderer"]
    TripRepository <|.. SqliteTripRepository
    SqliteTripRepository ..> UnreadableTripError : «create»
    TotalsRepository <|.. TotalsStore
    AnswerCache <|.. AnswerStore
    AnswerStore ..> RenderedAnswer : «create»
    AnswerRenderer <|.. TripRenderer
    AnswerCache ..> AnswerEntry : «use»
```
