# Package `domain/decoding`

From the records of a trip to its samples and events. Sequence: [`decoding.md`](../decoding.md).

```mermaid
%% uml packages TB: domain/decoding
flowchart TB
    domain_analysis["«package»<br/><b>domain::analysis</b>"]
    domain_dating["«package»<br/><b>domain::dating</b>"]
    domain_decoding["«package»<br/><b>domain::decoding</b>"]
    domain_recording["«package»<br/><b>domain::recording</b>"]
    domain_signals["«package»<br/><b>domain::signals</b>"]
    domain_trips["«package»<br/><b>domain::trips</b>"]
    domain_decoding -. «import» .-> domain_analysis
    domain_decoding -. «import» .-> domain_dating
    domain_decoding -. «import» .-> domain_recording
    domain_decoding -. «import» .-> domain_signals
    domain_decoding -. «import» .-> domain_trips
```

## Contents

```mermaid
%% uml classes LR: domain/decoding.py DecodedTrip | Decoder PassiveIsoTp TripOrigin Event ClockReading
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class domain_decoding["decoding"] {
        <<module>>
        +decode_trip(records, origin, defs) DecodedTrip
        +recorded_signals(defs) list[RecordedSignal]
        +request_source(service, ident) str
    }
    class DecodedTrip {
        +signals: list[RecordedSignal]
        +samples: Samples
        +duration_s: float
        +count: int
        +first: float | None
        +last: float | None
    }
    class Decoder["domain::signals::Decoder"]
    class PassiveIsoTp["domain::signals::PassiveIsoTp"]
    class TripOrigin["domain::dating::TripOrigin"]
    class Event["domain::signals::Event"]
    class ClockReading["domain::recording::ClockReading"]
    domain_decoding ..> DecodedTrip : «create»
    domain_decoding ..> Decoder : «create»
    domain_decoding ..> PassiveIsoTp : «create»
    domain_decoding ..> Event : «create»
    DecodedTrip --> "1" TripOrigin : +origin
    DecodedTrip --> "*" Event : +events
    DecodedTrip --> "0..1" ClockReading : +clock_reading
```
