# Package `application/reception`

Cuts the archive into trips, names them, publishes them.

```mermaid
%% uml packages TB: application/reception
flowchart TB
    application_reception["«package»<br/><b>application::reception</b>"]
    domain_dating["«package»<br/><b>domain::dating</b>"]
    domain_recording["«package»<br/><b>domain::recording</b>"]
    application_reception -. «import» .-> domain_dating
    application_reception -. «import» .-> domain_recording
```

## The cutting thread

```mermaid
%% uml classes TB: CutArchive CaptureCutter CuttingQueue StorageError | CuttingThread CaptureStore
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class CutArchive {
        -open_cutter: Callable[[str], CaptureCutter]
        +resume(cards: Iterable[str])
        +execute(card, written, arrival)
        +settle(now: float)
        +open_trips() set[str]
        +cutter(card: str) CaptureCutter
    }
    class CaptureCutter {
        <<interface>>
        +resume()
        +received(piece, arrival)
        +settle(now: float)
        +close()
        +session_ids() set[str]
    }
    class CuttingQueue {
        <<interface>>
        +cut(card, written, arrival)
        +settle(now: float)
        +stop()
    }
    class StorageError
    class CuttingThread["infrastructure::background::CuttingThread"]
    class CaptureStore["infrastructure::captures::CaptureStore"]
    CutArchive --> "*" CaptureCutter : -cutters
    CutArchive ..> StorageError : «use»
    CuttingThread --> "1" CutArchive : -cutting
    CuttingQueue <|.. CuttingThread
    CaptureCutter <|.. CaptureStore
    CaptureStore ..> StorageError : «create»
```

`CutArchive` opens one `CaptureCutter` per card, and puts it aside when the storage fails (`StorageError`).

## The archive

```mermaid
%% uml classes LR: ArchiveRepository ArchiveResult WrittenPiece ArchiveFormatError | ArchiveStore
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class ArchiveRepository {
        <<interface>>
        +receive(card, first, body) ArchiveResult
    }
    class ArchiveResult {
        +next_seq: int
        +stored: int
        +duplicate: int
        +gaps: int
    }
    class WrittenPiece {
        +capture: str
        +offset: int
        +data: bytes
    }
    class ArchiveFormatError
    class ArchiveStore["infrastructure::archive::ArchiveStore"]
    ArchiveResult --> "*" WrittenPiece : +written
    ArchiveRepository <|.. ArchiveStore
```

## Naming and publishing

```mermaid
%% uml classes LR: application/reception.py PublishedTrips ClockRepository | SessionFolder ClockCalibrationFile
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class application_reception["reception"] {
        <<module>>
        +free_name(start, trips, open_trips) str
        +publish_trip(trips, clock, session_id, built, truncated, when)
    }
    class PublishedTrips {
        <<interface>>
        +holds(session_id: str) bool
        +publish(session_id, built, truncated, when) ClockReading | None
    }
    class ClockRepository {
        <<interface>>
        +read() ClockCalibration
        +save(calibration: ClockCalibration)
    }
    class SessionFolder["infrastructure::sessions::SessionFolder"]
    class ClockCalibrationFile["infrastructure::board::ClockCalibrationFile"]
    PublishedTrips <|.. SessionFolder
    ClockRepository <|.. ClockCalibrationFile
    application_reception ..> PublishedTrips : «use»
    application_reception ..> ClockRepository : «use»
```
