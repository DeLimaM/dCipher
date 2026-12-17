# Package `infrastructure/tripformat`

Trip files of the board. Format: [`protocols.md`](../../protocols.md#10-binary-trip-format).

```mermaid
%% uml packages TB: infrastructure/tripformat
flowchart TB
    domain_trip["«package»<br/><b>domain::trip</b>"]
    infrastructure_tripformat["«package»<br/><b>infrastructure::tripformat</b>"]
    infrastructure_tripformat -. «import» .-> domain_trip
```

## Classes

```mermaid
%% uml classes LR: infrastructure/tripformat | Trip TripFrame TripEvent
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class TripFormatError
    class TripParser {
        +parse(body: bytes) Trip$
        +header(body: bytes | bytearray) Trip$
        +record(body, pos, ms) tuple[int, int, TripFrame | TripEvent]$
    }
    class TripReader {
        +path: Path
        +limit: int | None
    }
    class TripStream {
        +feed(chunk) list[TripFrame | TripEvent]
        +pending: int
    }
    class TripWriter {
        +add(record: TripFrame | TripEvent)
    }
    class Trip["domain::trip::Trip"]
    class TripFrame["domain::trip::TripFrame"]
    class TripEvent["domain::trip::TripEvent"]
    TripParser ..> TripFormatError : «create»
    TripParser ..> Trip : «create»
    TripParser ..> TripFrame : «create»
    TripParser ..> TripEvent : «create»
    TripReader *--> "1" TripParser : +header
    TripReader ..> TripStream : «create»
    TripStream ..> TripParser : «use»
    TripStream --> "0..1" Trip : +trip
    TripWriter ..> TripFrame : «use»
```

`TripReader` reads in blocks, `TripWriter` writes as a stream: memory does not depend on the length of a trip.
