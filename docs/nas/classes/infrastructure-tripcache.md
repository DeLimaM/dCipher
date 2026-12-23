# Package `infrastructure/tripcache`

What was computed about each trip, kept in `<sessions>/.cache/`.

```mermaid
%% uml packages TB: infrastructure/tripcache
flowchart TB
    application_answers["«package»<br/><b>application::answers</b>"]
    domain_analysis["«package»<br/><b>domain::analysis</b>"]
    domain_trips["«package»<br/><b>domain::trips</b>"]
    infrastructure_tripcache["«package»<br/><b>infrastructure::tripcache</b>"]
    infrastructure_tripcache -. «import» .-> application_answers
    infrastructure_tripcache -. «import» .-> domain_analysis
    infrastructure_tripcache -. «import» .-> domain_trips
```

## The folder, and what is kept in it

```mermaid
%% uml classes LR: TripCache SeriesStore DescriptionStore AnswerStore TotalsStore | TripTotals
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
    class TotalsStore {
        +find(trip) TripTotals | None
        +save(trip, totals)
        +forget_others(trips: TripList)
    }
    class TripTotals["domain::analysis::TripTotals"]
    SeriesStore --> "1" TripCache : -cache
    DescriptionStore --> "1" TripCache : -cache
    AnswerStore --> "1" TripCache : -cache
    TotalsStore --> "1" TripCache : -cache
    TotalsStore --> "*" TripTotals : -memory
```

## When the code changes

```mermaid
%% uml classes LR: infrastructure/tripcache.py | RecordedTrips
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class infrastructure_tripcache["tripcache"] {
        <<module>>
        +modules_among(code) list[Path]
        +code_fingerprint(code: Iterable[Path]) str
    }
    class RecordedTrips["composition::RecordedTrips"]
    RecordedTrips ..> infrastructure_tripcache : «use»
```
