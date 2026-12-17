# Package `composition`

Builds the objects of the two services and wires them together.

## The two services

```mermaid
%% uml classes LR: ReceptionApp DashboardApp | ReceptionStorage TripActions
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class ReceptionApp {
        -log: Callable[[str], None]
        +access(board_token, allow_from) Access$
        +server(address, access) IngestServer
        +preparing() PreparingThread
    }
    class DashboardApp {
        +access(host, extra_hosts, allow_from) Access$
        +server(address, access, log) HttpService
    }
    class ReceptionStorage
    class TripActions
    ReceptionApp --> "1" ReceptionStorage : -storage
    ReceptionApp ..> TripActions : «create»
    DashboardApp *--> "1" TripActions : +actions
```

## The trips, shared by both services

```mermaid
%% uml classes LR: TripActions | ListTrips SumUpTrip PrepareAnswers SignalStatuses SignalCatalog TripAnswers TripRenderer SqliteTripRepository TotalsStore AnswerStore TripCache
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class TripActions
    class ListTrips["application::trips::ListTrips"]
    class SumUpTrip["application::trips::SumUpTrip"]
    class PrepareAnswers["application::trips::PrepareAnswers"]
    class SignalStatuses["application::trips::SignalStatuses"]
    class SignalCatalog["application::trips::SignalCatalog"]
    class TripAnswers["web::dashboard::TripAnswers"]
    class TripRenderer["web::dashboard::TripRenderer"]
    class SqliteTripRepository["infrastructure::sessions::SqliteTripRepository"]
    class TotalsStore["infrastructure::tripcache::TotalsStore"]
    class AnswerStore["infrastructure::tripcache::AnswerStore"]
    class TripCache["infrastructure::tripcache::TripCache"]
    TripActions *--> "1" ListTrips : +list_trips
    TripActions *--> "1" SumUpTrip : +sum_up
    TripActions *--> "1" PrepareAnswers : +prepare
    TripActions *--> "1" SignalStatuses : +statuses
    TripActions ..> SignalCatalog : «create»
    TripActions *--> "1" TripAnswers : +answers
    TripActions *--> "1" TripRenderer : +renderer
    TripActions *--> "1" SqliteTripRepository : +trips
    TripActions *--> "1" TotalsStore : +totals
    TripActions ..> AnswerStore : «create»
    TripActions *--> "1" TripCache : +cache
```

## The data folder of the reception

```mermaid
%% uml classes LR: ReceptionStorage | ArchiveStore ClockCalibrationFile CutArchive CaptureFolder CaptureStore DateCapture NameTrip PublishTrip TripAssembler SessionFolder TripDecoder
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class ReceptionStorage {
        +root: Path
        +defs: Definitions
    }
    class ArchiveStore["infrastructure::archive::ArchiveStore"]
    class ClockCalibrationFile["infrastructure::board::ClockCalibrationFile"]
    class CutArchive["application::reception::CutArchive"]
    class CaptureFolder["infrastructure::captures::CaptureFolder"]
    class CaptureStore["infrastructure::captures::CaptureStore"]
    class DateCapture["application::reception::DateCapture"]
    class NameTrip["application::reception::NameTrip"]
    class PublishTrip["application::reception::PublishTrip"]
    class TripAssembler["infrastructure::captures::TripAssembler"]
    class SessionFolder["infrastructure::sessions::SessionFolder"]
    class TripDecoder["infrastructure::sessions::TripDecoder"]
    ReceptionStorage *--> "1" ArchiveStore : +archive
    ReceptionStorage *--> "1" ClockCalibrationFile : +clock
    ReceptionStorage *--> "1" CutArchive : +cutting
    ReceptionStorage ..> CaptureFolder : «create»
    ReceptionStorage ..> CaptureStore : «create»
    ReceptionStorage ..> DateCapture : «create»
    ReceptionStorage ..> NameTrip : «create»
    ReceptionStorage ..> PublishTrip : «create»
    ReceptionStorage ..> TripAssembler : «create»
    ReceptionStorage *--> "1" SessionFolder : -published
    ReceptionStorage ..> TripDecoder : «create»
```

## `dcipher ingest`

```mermaid
%% uml classes LR: ReceptionApp | IngestServer CuttingThread PreparingThread ArchiveController DeviceController TableController BoardConfigController FirmwareController HealthController
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class ReceptionApp {
        -log: Callable[[str], None]
        +access(board_token, allow_from) Access$
        +server(address, access) IngestServer
        +preparing() PreparingThread
    }
    class IngestServer["web::reception::IngestServer"]
    class CuttingThread["infrastructure::background::CuttingThread"]
    class PreparingThread["infrastructure::background::PreparingThread"]
    class ArchiveController["web::reception::ArchiveController"]
    class DeviceController["web::reception::DeviceController"]
    class TableController["web::reception::TableController"]
    class BoardConfigController["web::reception::BoardConfigController"]
    class FirmwareController["web::reception::FirmwareController"]
    class HealthController["web::reception::HealthController"]
    ReceptionApp ..> IngestServer : «create»
    ReceptionApp ..> CuttingThread : «create»
    ReceptionApp ..> PreparingThread : «create»
    ReceptionApp ..> ArchiveController : «create»
    ReceptionApp ..> DeviceController : «create»
    ReceptionApp ..> TableController : «create»
    ReceptionApp ..> BoardConfigController : «create»
    ReceptionApp ..> FirmwareController : «create»
    ReceptionApp ..> HealthController : «create»
```

## `dcipher dash`

```mermaid
%% uml classes LR: DashboardApp | HttpService TripController TripsController AllTripsController BoardController StaticController HealthController
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class DashboardApp {
        +actions: TripActions
        +access(host, extra_hosts, allow_from) Access$
        +server(address, access, log) HttpService
    }
    class HttpService["web::http::HttpService"]
    class TripController["web::dashboard::TripController"]
    class TripsController["web::dashboard::TripsController"]
    class AllTripsController["web::dashboard::AllTripsController"]
    class BoardController["web::dashboard::board::BoardController"]
    class StaticController["web::dashboard::StaticController"]
    class HealthController["web::reception::HealthController"]
    DashboardApp ..> HttpService : «create»
    DashboardApp ..> TripController : «create»
    DashboardApp ..> TripsController : «create»
    DashboardApp ..> AllTripsController : «create»
    DashboardApp ..> BoardController : «create»
    DashboardApp ..> StaticController : «create»
    DashboardApp ..> HealthController : «create»
```

## `dcipher redecode`

```mermaid
%% uml classes LR: Redecode | FrameRecorder RawLog SessionDb
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class Redecode {
        +execute(raw, out, overwrite) Path
    }
    class FrameRecorder["infrastructure::sessions::FrameRecorder"]
    class RawLog["infrastructure::sessions::RawLog"]
    class SessionDb["infrastructure::sessions::SessionDb"]
    Redecode ..> FrameRecorder : «create»
    Redecode ..> RawLog : «use»
    Redecode ..> SessionDb : «create»
```
