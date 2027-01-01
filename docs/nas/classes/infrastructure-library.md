# Package `infrastructure/library`

The trips of a folder: their recordings, and the files made of them.

```mermaid
%% uml packages TB: infrastructure/library
flowchart TB
    application_trips["«package»<br/><b>application::trips</b>"]
    domain_analysis["«package»<br/><b>domain::analysis</b>"]
    domain_cutting["«package»<br/><b>domain::cutting</b>"]
    domain_dating["«package»<br/><b>domain::dating</b>"]
    domain_decoding["«package»<br/><b>domain::decoding</b>"]
    domain_trips["«package»<br/><b>domain::trips</b>"]
    infrastructure_candump["«package»<br/><b>infrastructure::candump</b>"]
    infrastructure_files["«package»<br/><b>infrastructure::files</b>"]
    infrastructure_library["«package»<br/><b>infrastructure::library</b>"]
    infrastructure_tripfile["«package»<br/><b>infrastructure::tripfile</b>"]
    infrastructure_tripformat["«package»<br/><b>infrastructure::tripformat</b>"]
    infrastructure_library -. «import» .-> application_trips
    infrastructure_library -. «import» .-> domain_analysis
    infrastructure_library -. «import» .-> domain_cutting
    infrastructure_library -. «import» .-> domain_dating
    infrastructure_library -. «import» .-> domain_decoding
    infrastructure_library -. «import» .-> domain_trips
    infrastructure_library -. «import» .-> infrastructure_candump
    infrastructure_library -. «import» .-> infrastructure_files
    infrastructure_library -. «import» .-> infrastructure_tripfile
    infrastructure_library -. «import» .-> infrastructure_tripformat
```

## Contents

```mermaid
%% uml classes LR: TripFolder | TripLibrary TripFile TripHead TripReader TripWriter LogReader
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class TripFolder {
        +root: Path
        +version: str
        +holds(trip_id: str) bool
        +keep_recording(trip_id, span) Recording | None
        +remove(trip_id: str)
        +recording(trip_id: str) Recording
        +to_make() list[str]
        +save(trip: MadeTrip)
        +all() TripList
        +content(trip_id: str) DecodedTrip
        +totals(trip) TripTotals | None
        +answer(trip, kind) RenderedAnswer | None
        +overview(trips) RenderedAnswer | None
        +overview_of_another_version() RenderedAnswer | None
        +save_overview(trips, answer)
    }
    class TripLibrary["application::trips::TripLibrary"] {
        <<interface>>
    }
    class TripFile["infrastructure::tripfile::TripFile"]
    class TripHead["infrastructure::tripfile::TripHead"]
    class TripReader["infrastructure::tripformat::TripReader"]
    class TripWriter["infrastructure::tripformat::TripWriter"]
    class LogReader["infrastructure::candump::LogReader"]
    TripLibrary <|.. TripFolder
    TripFolder ..> TripFile : «create»
    TripFolder --> "*" TripHead : -heads
    TripFolder ..> TripWriter : «create»
    TripFolder ..> LogReader : «create»
```
