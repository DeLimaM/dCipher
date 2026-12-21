# Package `application/ports`

What the actions expect from the outside, and who provides it.

```mermaid
%% uml packages TB: application/ports
flowchart TB
    application_ports["«package»<br/><b>application::ports</b>"]
    domain_analysis["«package»<br/><b>domain::analysis</b>"]
    domain_board["«package»<br/><b>domain::board</b>"]
    domain_dating["«package»<br/><b>domain::dating</b>"]
    domain_trip["«package»<br/><b>domain::trip</b>"]
    application_ports -. «import» .-> domain_analysis
    application_ports -. «import» .-> domain_board
    application_ports -. «import» .-> domain_dating
    application_ports -. «import» .-> domain_trip
```

## Reception

```mermaid
%% uml classes LR: ArchiveRepository CuttingQueue CaptureCutter PublishedTrips ClockRepository | ArchiveStore CuttingThread CaptureStore SessionFolder ClockCalibrationFile
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class ArchiveRepository {
        <<interface>>
        +receive(card, first, body) ArchiveResult
    }
    class CuttingQueue {
        <<interface>>
        +cut(card, written, arrival)
        +settle(now: float)
        +stop()
    }
    class CaptureCutter {
        <<interface>>
        +resume()
        +received(piece, arrival)
        +settle(now: float)
        +close()
        +session_ids() set[str]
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
    class ArchiveStore["infrastructure::archive::ArchiveStore"]
    class CuttingThread["infrastructure::background::CuttingThread"]
    class CaptureStore["infrastructure::captures::CaptureStore"]
    class SessionFolder["infrastructure::sessions::SessionFolder"]
    class ClockCalibrationFile["infrastructure::board::ClockCalibrationFile"]
    ArchiveRepository <|.. ArchiveStore
    CuttingQueue <|.. CuttingThread
    CaptureCutter <|.. CaptureStore
    PublishedTrips <|.. SessionFolder
    ClockRepository <|.. ClockCalibrationFile
```

## Trips

```mermaid
%% uml classes LR: TripRepository TotalsRepository AnswerCache AnswerRenderer | SqliteTripRepository TotalsStore AnswerStore TripRenderer
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class TripRepository {
        <<interface>>
        +all() TripList
        +files() set[str]
        +series(trip: TripDescription) TripSeries
        +series_once(trip) TripSeries
        +release_series()
        +store_series(trip: TripDescription) bool
        +signals(trip) list[RecordedSignal]
        +diagnostics(trip) TripDiagnostics
    }
    class TotalsRepository {
        <<interface>>
        +find(trip) TripTotals | None
        +save(trip, totals)
        +forget_others(trips: TripList)
    }
    class AnswerCache {
        <<interface>>
        +has(entry: AnswerEntry) bool
        +read(entry) RenderedAnswer | None
        +save(entry, answer) bool
        +keep_only(subjects: set[str])
    }
    class AnswerRenderer {
        <<interface>>
        +of_trip(trip, kind) RenderedAnswer
        +of_all(trips: TripList) RenderedAnswer
    }
    class SqliteTripRepository["infrastructure::sessions::SqliteTripRepository"]
    class TotalsStore["infrastructure::tripcache::TotalsStore"]
    class AnswerStore["infrastructure::tripcache::AnswerStore"]
    class TripRenderer["web::dashboard::TripRenderer"]
    TripRepository <|.. SqliteTripRepository
    TotalsRepository <|.. TotalsStore
    AnswerCache <|.. AnswerStore
    AnswerRenderer <|.. TripRenderer
```

## Board

```mermaid
%% uml classes LR: BoardStatusRepository BoardJournal UploadHistory WakeRepository BoardConfigRepository FirmwareRepository | DeviceStatusFile BootJournal HeapJournal WakeJournal BoardConfigFile FirmwareFile
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class BoardStatusRepository {
        <<interface>>
        +read() BoardStatus | None
        +save(status: BoardStatus)
    }
    class BoardJournal {
        <<interface>>
        +add(status: BoardStatus)
    }
    class UploadHistory {
        <<interface>>
        +last_upload() UploadRun | None
    }
    class WakeRepository {
        <<interface>>
        +save(records, received) int | None
    }
    class BoardConfigRepository {
        <<interface>>
        +current() tuple[BoardConfig | None, str]
    }
    class FirmwareRepository {
        <<interface>>
        +current() tuple[FirmwareImage | None, str]
    }
    class DeviceStatusFile["infrastructure::board::DeviceStatusFile"]
    class BootJournal["infrastructure::board::BootJournal"]
    class HeapJournal["infrastructure::board::HeapJournal"]
    class WakeJournal["infrastructure::board::WakeJournal"]
    class BoardConfigFile["infrastructure::board::BoardConfigFile"]
    class FirmwareFile["infrastructure::board::FirmwareFile"]
    BoardStatusRepository <|.. DeviceStatusFile
    BoardJournal <|.. BootJournal
    BoardJournal <|.. HeapJournal
    UploadHistory <|.. HeapJournal
    WakeRepository <|.. WakeJournal
    BoardConfigRepository <|.. BoardConfigFile
    FirmwareRepository <|.. FirmwareFile
```

## Values and errors

```mermaid
%% uml classes LR: ArchiveResult WrittenPiece AnswerEntry RenderedAnswer ArchiveFormatError StorageError UnreadableTripError | SectorParser CutArchive PrepareAnswers AnswerStore
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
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
    class AnswerEntry {
        +subject: str
        +kind: str
        +key: str
    }
    class RenderedAnswer {
        +etag: str
        +compressed: bytes
    }
    class ArchiveFormatError
    class StorageError
    class UnreadableTripError
    class SectorParser["infrastructure::archive::SectorParser"]
    class CutArchive["application::reception::CutArchive"]
    class PrepareAnswers["application::trips::PrepareAnswers"]
    class AnswerStore["infrastructure::tripcache::AnswerStore"]
    ArchiveResult --> "*" WrittenPiece : +written
    SectorParser ..> ArchiveFormatError : «create»
    CutArchive ..> StorageError : «use»
    PrepareAnswers ..> UnreadableTripError : «use»
    AnswerStore ..> RenderedAnswer : «create»
    AnswerStore ..> AnswerEntry : «use»
```
