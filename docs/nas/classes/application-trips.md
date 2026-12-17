# Package `application/trips`

Lists and shows the trips, prepares the answers of the dashboard.

```mermaid
%% uml packages TB: application/trips
flowchart TB
    application_ports["«package»<br/><b>application::ports</b>"]
    application_trips["«package»<br/><b>application::trips</b>"]
    domain_analysis["«package»<br/><b>domain::analysis</b>"]
    domain_signals["«package»<br/><b>domain::signals</b>"]
    domain_trip["«package»<br/><b>domain::trip</b>"]
    application_trips -. «import» .-> application_ports
    application_trips -. «import» .-> domain_analysis
    application_trips -. «import» .-> domain_signals
    application_trips -. «import» .-> domain_trip
```

## Showing a trip

```mermaid
%% uml classes TB: ShowTripData ShowTripStats ShowTripEvents SignalCatalog SignalStatuses | TripRepository Span
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class ShowTripData {
        +execute(trip: TripDescription) TripData
    }
    class ShowTripStats {
        +execute(trip, start, end) TripStats
    }
    class ShowTripEvents {
        +execute(trip: TripDescription) TripEvents
    }
    class SignalCatalog {
        +of(trip) dict[str, CatalogEntry]
    }
    class SignalStatuses {
        +current() dict[str, str]
    }
    class TripRepository["application::ports::TripRepository"] {
        <<interface>>
    }
    class Span["domain::analysis::Span"]
    ShowTripData --> "1" SignalCatalog : -catalog
    ShowTripData --> "1" TripRepository : -trips
    ShowTripStats --> "1" SignalStatuses : -statuses
    ShowTripStats --> "1" TripRepository : -trips
    ShowTripStats ..> Span : «create»
    ShowTripEvents --> "1" SignalCatalog : -catalog
    ShowTripEvents --> "1" TripRepository : -trips
    SignalCatalog --> "1" SignalStatuses : -statuses
    SignalCatalog --> "1" TripRepository : -trips
    SignalStatuses --> "1" TripRepository : -trips
```

## What they return: curves, events

```mermaid
%% uml classes TB: TripData TripEvents | TripDescription TripSeries TripDiagnostics CatalogEntry
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class TripData
    class TripEvents
    class TripDescription["domain::trip::TripDescription"]
    class TripSeries["domain::analysis::TripSeries"]
    class TripDiagnostics["domain::trip::TripDiagnostics"]
    class CatalogEntry["domain::trip::CatalogEntry"]
    TripData --> "1" TripDescription : +trip
    TripData --> "1" TripSeries : +series
    TripData --> "*" CatalogEntry : +catalog
    TripEvents --> "1" TripDiagnostics : +diagnostics
    TripEvents --> "*" CatalogEntry : +catalog
```

## What they return: statistics

```mermaid
%% uml classes TB: TripStats | TripIndicators MeasureRow PhaseRun HeatMap GGCloud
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
    class TripIndicators["domain::analysis::TripIndicators"]
    class MeasureRow["domain::analysis::MeasureRow"]
    class PhaseRun["domain::analysis::PhaseRun"]
    class HeatMap["domain::analysis::HeatMap"]
    class GGCloud["domain::analysis::GGCloud"]
    TripStats --> "1" TripIndicators : +indicators
    TripStats --> "*" MeasureRow : +table
    TripStats --> "*" PhaseRun : +phases
    TripStats --> "0..1" HeatMap : +heat_map
    TripStats --> "0..1" GGCloud : +gg_cloud
```

## Listing and adding up

```mermaid
%% uml classes TB: ListTrips SumUpTrip ShowAllTrips TripsOverview | TripRepository TotalsRepository AllTrips
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class ListTrips {
        +execute() TripList
    }
    class SumUpTrip {
        +execute(trip: TripDescription) TripTotals
    }
    class ShowAllTrips {
        +execute(trips: TripList) TripsOverview
    }
    class TripsOverview {
        +statuses: dict[str, str]
    }
    class TripRepository["application::ports::TripRepository"] {
        <<interface>>
    }
    class TotalsRepository["application::ports::TotalsRepository"] {
        <<interface>>
    }
    class AllTrips["domain::analysis::AllTrips"]
    ListTrips --> "1" TripRepository : -trips
    SumUpTrip --> "1" TripRepository : -trips
    SumUpTrip --> "1" TotalsRepository : -totals
    ShowAllTrips --> "1" SumUpTrip : -sum_up
    ShowAllTrips ..> TripsOverview : «create»
    ShowAllTrips --> "1" TotalsRepository : -totals
    ShowAllTrips ..> AllTrips : «create»
    TripsOverview --> "1" AllTrips : +total
```

## Preparing the answers ahead

```mermaid
%% uml classes TB: PrepareAnswers AnswerContext | TripRepository SumUpTrip AnswerCache AnswerRenderer
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class PrepareAnswers {
        +execute() int
    }
    class AnswerContext {
        +definitions: str
        +statuses: dict[str, str]
        +of(defs, statuses) AnswerContext$
        +of_trip(trip, kind) AnswerEntry
        +of_all(trips: TripList) AnswerEntry
    }
    class TripRepository["application::ports::TripRepository"] {
        <<interface>>
    }
    class SumUpTrip
    class AnswerCache["application::ports::AnswerCache"] {
        <<interface>>
    }
    class AnswerRenderer["application::ports::AnswerRenderer"] {
        <<interface>>
    }
    PrepareAnswers ..> AnswerContext : «use»
    PrepareAnswers --> "1" TripRepository : -trips
    PrepareAnswers --> "1" SumUpTrip : -sum_up
    PrepareAnswers --> "1" AnswerCache : -cache
    PrepareAnswers --> "1" AnswerRenderer : -renderer
```
