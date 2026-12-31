# Package `application/answers`

What each page of the dashboard shows.

```mermaid
%% uml packages TB: application/answers
flowchart TB
    application_answers["«package»<br/><b>application::answers</b>"]
    domain_analysis["«package»<br/><b>domain::analysis</b>"]
    domain_decoding["«package»<br/><b>domain::decoding</b>"]
    domain_describing["«package»<br/><b>domain::describing</b>"]
    domain_signals["«package»<br/><b>domain::signals</b>"]
    domain_trips["«package»<br/><b>domain::trips</b>"]
    application_answers -. «import» .-> domain_analysis
    application_answers -. «import» .-> domain_decoding
    application_answers -. «import» .-> domain_describing
    application_answers -. «import» .-> domain_signals
    application_answers -. «import» .-> domain_trips
```

## Curves, events

```mermaid
%% uml classes TB: TripData TripEvents application/answers.py | TripSeries TripDiagnostics CatalogEntry
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class TripData {
        +trip: TripDescription
        +catalog: Catalog
    }
    class TripEvents {
        +catalog: Catalog
        +of(trip, defs) TripEvents$
    }
    class application_answers["answers"] {
        <<module>>
        +all_series(trip: DecodedTrip) TripSeries
        +whole_trip(trip, series) Span
        +catalog_of(trip, defs) Catalog
        +add_up(trips, totals) AllTrips
    }
    class TripSeries["domain::analysis::TripSeries"]
    class TripDiagnostics["domain::trips::TripDiagnostics"]
    class CatalogEntry["domain::trips::CatalogEntry"]
    TripData --> "1" TripSeries : +series
    TripEvents ..> application_answers : «use»
    TripEvents --> "1" TripDiagnostics : +diagnostics
    application_answers ..> TripSeries : «create»
    application_answers ..> CatalogEntry : «create»
```

## Statistics

```mermaid
%% uml classes TB: TripStats | TripIndicators MeasureRow PhaseRun HeatMap GGCloud Span
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class TripStats {
        +t0: float
        +start: float
        +end: float
        +of(trip, span) TripStats$
    }
    class TripIndicators["domain::analysis::TripIndicators"]
    class MeasureRow["domain::analysis::MeasureRow"]
    class PhaseRun["domain::analysis::PhaseRun"]
    class HeatMap["domain::analysis::HeatMap"]
    class GGCloud["domain::analysis::GGCloud"]
    class Span["domain::analysis::Span"]
    TripStats --> "1" TripIndicators : +indicators
    TripStats --> "*" MeasureRow : +table
    TripStats --> "*" PhaseRun : +phases
    TripStats --> "0..1" HeatMap : +heat_map
    TripStats --> "0..1" GGCloud : +gg_cloud
    TripStats ..> Span : «use»
```
