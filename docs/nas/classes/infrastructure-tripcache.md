# Package `infrastructure/tripcache`

What was computed about each trip, kept in `<sessions>/.cache/`.

```mermaid
%% uml packages TB: infrastructure/tripcache
flowchart TB
    application_ports["«package»<br/><b>application::ports</b>"]
    domain_analysis["«package»<br/><b>domain::analysis</b>"]
    domain_trip["«package»<br/><b>domain::trip</b>"]
    infrastructure_tripcache["«package»<br/><b>infrastructure::tripcache</b>"]
    infrastructure_tripcache -. «import» .-> application_ports
    infrastructure_tripcache -. «import» .-> domain_analysis
    infrastructure_tripcache -. «import» .-> domain_trip
```

## The folder, and what is kept in it

```mermaid
%% uml classes LR: TripCache SeriesStore DescriptionStore AnswerStore
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class TripCache {
        +get(file, kind, key) Any | None
        +put(file, kind, key, value)
        +has_bytes(file, kind, key) bool
        +get_bytes(file, kind, key) tuple[Any, bytes] | None
        +put_bytes(file, kind, key, note, payload) bool
        +purge(files: set[str]) int
        +json_path(file: str, kind: str) Path
        +bytes_path(file: str, kind: str) Path
    }
    class SeriesStore {
        +has(trip: TripDescription) bool
        +find(trip: TripDescription) Samples | None
        +save(trip, samples) bool
    }
    class DescriptionStore {
        +find(file, key) TripDescription | None
        +save(file, key, description)
    }
    class AnswerStore {
        +has(entry: AnswerEntry) bool
        +read(entry) RenderedAnswer | None
        +save(entry, answer) bool
        +keep_only(subjects: set[str])
    }
    SeriesStore --> "1" TripCache : -cache
    DescriptionStore --> "1" TripCache : -cache
    AnswerStore --> "1" TripCache : -cache
```

## The totals

```mermaid
%% uml classes LR: TotalsStore TotalsCodec | TripCache TripTotals
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class TotalsStore {
        +find(trip) TripTotals | None
        +save(trip, totals)
        +forget_others(trips: TripList)
    }
    class TotalsCodec {
        +to_json(totals: TripTotals) dict[str, Any]$
        +from_json(stored) TripTotals$
    }
    class TripCache
    class TripTotals["domain::analysis::TripTotals"]
    TotalsStore ..> TotalsCodec : «use»
    TotalsStore --> "1" TripCache : -cache
    TotalsStore --> "*" TripTotals : -memory
    TotalsCodec ..> TripTotals : «create»
```

## When the code changes

```mermaid
%% uml classes LR: CodeFingerprint | TripActions
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class CodeFingerprint {
        +value() str
    }
    class TripActions["composition::TripActions"]
    TripActions ..> CodeFingerprint : «create»
```
