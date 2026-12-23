# Package `infrastructure/tripformat`

Trip files of the board. Format: [`protocols.md`](../../protocols.md#10-binary-trip-format).

```mermaid
%% uml packages TB: infrastructure/tripformat
flowchart TB
    domain_recording["«package»<br/><b>domain::recording</b>"]
    infrastructure_tripformat["«package»<br/><b>infrastructure::tripformat</b>"]
    infrastructure_tripformat -. «import» .-> domain_recording
```

## Contents

```mermaid
%% uml classes TB: infrastructure/tripformat | Trip TripFrame TripEvent
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class TripFormatError
    class TripStream {
        +feed(chunk) list[TripFrame | TripEvent]
        +pending: int
    }
    class TripReader {
        +path: Path
        +limit: int | None
    }
    class TripWriter {
        +add(record: TripFrame | TripEvent)
    }
    class infrastructure_tripformat["tripformat"] {
        <<module>>
        +parse_trip(body: bytes) Trip
        +parse_header(body: bytes | bytearray) Trip
        +parse_record(body, pos, ms) tuple[int, int, TripFrame | TripEvent]
    }
    class Trip["domain::recording::Trip"]
    class TripFrame["domain::recording::TripFrame"]
    class TripEvent["domain::recording::TripEvent"]
    TripStream ..> infrastructure_tripformat : «use»
    TripStream --> "0..1" Trip : +trip
    TripReader ..> TripStream : «create»
    TripReader ..> infrastructure_tripformat : «use»
    TripWriter ..> TripFrame : «use»
    infrastructure_tripformat ..> TripFormatError : «create»
    infrastructure_tripformat ..> Trip : «create»
    infrastructure_tripformat ..> TripFrame : «create»
    infrastructure_tripformat ..> TripEvent : «create»
```

`TripReader` reads in blocks, `TripWriter` writes as a stream: memory does not depend on the length of a trip.
