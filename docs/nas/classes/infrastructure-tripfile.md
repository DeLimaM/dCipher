# Package `infrastructure/tripfile`

The `.trip` file. Its tables: [`storage.md`](../../architecture/storage.md#the-trip-file).

```mermaid
%% uml packages TB: infrastructure/tripfile
flowchart TB
    application_trips["«package»<br/><b>application::trips</b>"]
    domain_analysis["«package»<br/><b>domain::analysis</b>"]
    domain_dating["«package»<br/><b>domain::dating</b>"]
    domain_decoding["«package»<br/><b>domain::decoding</b>"]
    domain_signals["«package»<br/><b>domain::signals</b>"]
    domain_trips["«package»<br/><b>domain::trips</b>"]
    infrastructure_tripfile["«package»<br/><b>infrastructure::tripfile</b>"]
    infrastructure_tripfile -. «import» .-> application_trips
    infrastructure_tripfile -. «import» .-> domain_analysis
    infrastructure_tripfile -. «import» .-> domain_dating
    infrastructure_tripfile -. «import» .-> domain_decoding
    infrastructure_tripfile -. «import» .-> domain_signals
    infrastructure_tripfile -. «import» .-> domain_trips
```

## Contents

```mermaid
%% uml classes LR: infrastructure/tripfile.py TripFile TripHead | MadeTrip DecodedTrip TripTotals RenderedAnswer
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class infrastructure_tripfile["tripfile"] {
        <<module>>
        +write_trip_file(path, version, trip)
    }
    class TripFile {
        +head() TripHead
        +totals() TripTotals | None
        +answer(kind: str) RenderedAnswer
        +content() DecodedTrip
    }
    class TripHead {
        +version: str
        +origin: TripOrigin
        +description: TripDescription
    }
    class MadeTrip["application::trips::MadeTrip"]
    class DecodedTrip["domain::decoding::DecodedTrip"]
    class TripTotals["domain::analysis::TripTotals"]
    class RenderedAnswer["application::trips::RenderedAnswer"]
    infrastructure_tripfile ..> TripTotals : «create»
    TripFile ..> TripHead : «create»
    TripFile ..> DecodedTrip : «create»
    TripFile ..> RenderedAnswer : «create»
    infrastructure_tripfile ..> MadeTrip : «use»
```
