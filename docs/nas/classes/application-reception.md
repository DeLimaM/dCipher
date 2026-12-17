# Package `application/reception`

Receives the archive, cuts it into trips, publishes them.

```mermaid
%% uml packages TB: application/reception
flowchart TB
    application_ports["«package»<br/><b>application::ports</b>"]
    application_reception["«package»<br/><b>application::reception</b>"]
    domain_dating["«package»<br/><b>domain::dating</b>"]
    domain_trip["«package»<br/><b>domain::trip</b>"]
    application_reception -. «import» .-> application_ports
    application_reception -. «import» .-> domain_dating
    application_reception -. «import» .-> domain_trip
```

## The request: keep the chunk, queue the cutting

```mermaid
%% uml classes LR: ReceiveArchive | ArchiveController ArchiveRepository CuttingQueue
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class ReceiveArchive {
        +execute(card, first, body, arrival) ArchiveResult
    }
    class ArchiveController["web::reception::ArchiveController"]
    class ArchiveRepository["application::ports::ArchiveRepository"] {
        <<interface>>
    }
    class CuttingQueue["application::ports::CuttingQueue"] {
        <<interface>>
    }
    ReceiveArchive --> "1" ArchiveRepository : -archive
    ReceiveArchive --> "1" CuttingQueue : -cutting
    ArchiveController --> "1" ReceiveArchive : -receive_archive
```

## The cutting thread

```mermaid
%% uml classes LR: CutArchive | CuttingThread CaptureCutter
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class CutArchive {
        -open_cutter: Callable[[str], CaptureCutter]
        +resume(cards: Iterable[str])
        +execute(card, written, arrival)
        +settle(now: float)
        +open_trips() set[str]
        +cutter(card: str) CaptureCutter
    }
    class CuttingThread["infrastructure::background::CuttingThread"]
    class CaptureCutter["application::ports::CaptureCutter"] {
        <<interface>>
    }
    CutArchive --> "*" CaptureCutter : -cutters
    CuttingThread --> "1" CutArchive : -cutting
```

## Dating, naming, publishing

```mermaid
%% uml classes LR: DateCapture NameTrip PublishTrip | PublishedTrips ClockRepository TripDater
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class DateCapture {
        +execute(capture, arrival) TripTime
    }
    class NameTrip {
        -open_trips: Callable[[], set[str]]
        +execute(start: float) str
    }
    class PublishTrip {
        +execute(session_id, built, truncated, when)
    }
    class PublishedTrips["application::ports::PublishedTrips"] {
        <<interface>>
    }
    class ClockRepository["application::ports::ClockRepository"] {
        <<interface>>
    }
    class TripDater["domain::dating::TripDater"]
    DateCapture --> "1" ClockRepository : -clock
    DateCapture ..> TripDater : «create»
    NameTrip --> "1" PublishedTrips : -trips
    PublishTrip --> "1" PublishedTrips : -trips
    PublishTrip --> "1" ClockRepository : -clock
```

`CutArchive` opens one `CaptureCutter` per card, and puts it aside when the storage fails (`StorageError`).
