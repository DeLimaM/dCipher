# Package `infrastructure/tripformat`

Trip files of the board. Format: [`trip-format.md`](../../protocols/trip-format.md).

```mermaid
%% uml packages TB: infrastructure/tripformat
flowchart TB
    domain_recording["«package»<br/><b>domain::recording</b>"]
    infrastructure_tripformat["«package»<br/><b>infrastructure::tripformat</b>"]
    infrastructure_tripformat -. «import» .-> domain_recording
```

## Contents

```mermaid
%% uml classes TB: infrastructure/tripformat | TripFrame TripEvent RecordingHeader
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class TripFormatError
    class TripReader {
        +path: Path
    }
    class TripWriter {
        +add(record: TripFrame | TripEvent)
    }
    class infrastructure_tripformat["tripformat"] {
        <<module>>
        +parse_header(body: bytes) RecordingHeader
        +parse_record(body, pos, ms) tuple[int, int, TripFrame | TripEvent]
    }
    class TripFrame["domain::recording::TripFrame"]
    class TripEvent["domain::recording::TripEvent"]
    class RecordingHeader["domain::recording::RecordingHeader"]
    TripReader ..> TripFormatError : «use»
    TripReader ..> infrastructure_tripformat : «use»
    TripWriter ..> TripFrame : «use»
    infrastructure_tripformat ..> TripFormatError : «create»
    infrastructure_tripformat ..> TripFrame : «create»
    infrastructure_tripformat ..> TripEvent : «create»
    infrastructure_tripformat ..> RecordingHeader : «create»
```

`TripReader` reads in blocks, `TripWriter` writes as a stream: memory does not depend on the length of a trip.
