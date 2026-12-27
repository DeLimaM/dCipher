# Package `composition`

Builds the objects of the two services and wires them together.

## The two services

```mermaid
%% uml classes LR: composition/commands.py composition/dashboard_app.py composition/reception_app.py | ReceptionStorage RecordedTrips
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class composition_commands["composition::commands"] {
        <<module>>
        +redecode(defs, raw, out, overwrite) Path
        +read_token(path: Path) str
        +cmd_ingest(args: argparse.Namespace) int
        +cmd_redecode(args: argparse.Namespace) int
        +cmd_screenlog(args: argparse.Namespace) int
        +cmd_dash(args: argparse.Namespace) int
        +add_commands(sub)
    }
    class composition_dashboard_app["composition::dashboard_app"] {
        <<module>>
        +dashboard_access(host, extra_hosts, allow_from) Access
        +dashboard_server(address, access, sessions, defs, board_status, static, log) HttpService
    }
    class composition_reception_app["composition::reception_app"] {
        <<module>>
        +board_access(board_token, allow_from) Access
        +reception_server(address, access, storage, settings, log) reception.IngestServer
        +preparing_thread(storage, log) PreparingThread
    }
    class ReceptionStorage
    class RecordedTrips
    composition_commands ..> composition_dashboard_app : «use»
    composition_commands ..> composition_reception_app : «use»
    composition_commands ..> ReceptionStorage : «create»
    composition_dashboard_app ..> RecordedTrips : «create»
    composition_reception_app ..> RecordedTrips : «create»
```

## The trips, shared by both services

```mermaid
%% uml classes LR: RecordedTrips | TripPages TripAnswers TripRenderer SqliteTripRepository TotalsStore AnswerStore TripCache application/answers.py
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class RecordedTrips {
        +answers(memory: ResponseCache) TripAnswers
        +prepare() int
    }
    class TripPages["application::answers::TripPages"]
    class TripAnswers["web::dashboard::TripAnswers"]
    class TripRenderer["web::dashboard::TripRenderer"]
    class SqliteTripRepository["infrastructure::sessions::SqliteTripRepository"]
    class TotalsStore["infrastructure::tripcache::TotalsStore"]
    class AnswerStore["infrastructure::tripcache::AnswerStore"]
    class TripCache["infrastructure::tripcache::TripCache"]
    class application_answers["answers"] {
        <<module>>
    }
    RecordedTrips *--> "1" TripPages : +pages
    RecordedTrips ..> TripAnswers : «create»
    RecordedTrips *--> "1" TripRenderer : -renderer
    RecordedTrips *--> "1" SqliteTripRepository : +trips
    RecordedTrips *--> "1" TotalsStore : +totals
    RecordedTrips *--> "1" AnswerStore : -stored
    RecordedTrips *--> "1" TripCache : +cache
    RecordedTrips ..> application_answers : «use»
```

## The data folder of the reception

```mermaid
%% uml classes LR: ReceptionStorage | ArchiveStore ClockCalibrationFile CutArchive CaptureFolder CaptureStore TripAssembler SessionFolder domain/dating.py application/reception.py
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
    class TripAssembler["infrastructure::captures::TripAssembler"]
    class SessionFolder["infrastructure::sessions::SessionFolder"]
    class domain_dating["dating"] {
        <<module>>
    }
    class application_reception["reception"] {
        <<module>>
    }
    ReceptionStorage *--> "1" ArchiveStore : +archive
    ReceptionStorage *--> "1" ClockCalibrationFile : +clock
    ReceptionStorage *--> "1" CutArchive : +cutting
    ReceptionStorage ..> CaptureFolder : «create»
    ReceptionStorage ..> CaptureStore : «create»
    ReceptionStorage ..> TripAssembler : «create»
    ReceptionStorage *--> "1" SessionFolder : -published
    ReceptionStorage ..> domain_dating : «use»
    ReceptionStorage ..> application_reception : «use»
```

## `dcipher ingest`

```mermaid
%% uml classes LR: composition/reception_app.py | IngestServer CuttingThread PreparingThread web/reception.py application/board.py
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class composition_reception_app["composition::reception_app"] {
        <<module>>
        +board_access(board_token, allow_from) Access
        +reception_server(address, access, storage, settings, log) reception.IngestServer
        +preparing_thread(storage, log) PreparingThread
    }
    class IngestServer["web::reception::IngestServer"]
    class CuttingThread["infrastructure::background::CuttingThread"]
    class PreparingThread["infrastructure::background::PreparingThread"]
    class web_reception["reception"] {
        <<module>>
    }
    class application_board["board"] {
        <<module>>
    }
    composition_reception_app ..> CuttingThread : «create»
    composition_reception_app ..> PreparingThread : «create»
    composition_reception_app ..> application_board : «use»
    composition_reception_app ..> IngestServer : «use»
```

## `dcipher dash`

```mermaid
%% uml classes LR: composition/dashboard_app.py | HttpService TripRoutes web/dashboard/board_page.py web/dashboard/routes.py
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class composition_dashboard_app["composition::dashboard_app"] {
        <<module>>
        +dashboard_access(host, extra_hosts, allow_from) Access
        +dashboard_server(address, access, sessions, defs, board_status, static, log) HttpService
    }
    class HttpService["web::http::HttpService"]
    class TripRoutes["web::dashboard::TripRoutes"]
    class web_dashboard_board_page["dashboard::board_page"] {
        <<module>>
    }
    class web_dashboard_routes["dashboard::routes"] {
        <<module>>
    }
    composition_dashboard_app ..> HttpService : «create»
    composition_dashboard_app ..> TripRoutes : «create»
    composition_dashboard_app ..> web_dashboard_board_page : «use»
    composition_dashboard_app ..> web_dashboard_routes : «use»
```

## `dcipher redecode`

```mermaid
%% uml classes LR: composition/commands.py | FrameRecorder SessionDb infrastructure/sessions/recording.py
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class composition_commands["composition::commands"] {
        <<module>>
        +redecode(defs, raw, out, overwrite) Path
        +read_token(path: Path) str
        +cmd_ingest(args: argparse.Namespace) int
        +cmd_redecode(args: argparse.Namespace) int
        +cmd_screenlog(args: argparse.Namespace) int
        +cmd_dash(args: argparse.Namespace) int
        +add_commands(sub)
    }
    class FrameRecorder["infrastructure::sessions::FrameRecorder"]
    class SessionDb["infrastructure::sessions::SessionDb"]
    class infrastructure_sessions_recording["sessions::recording"] {
        <<module>>
    }
    composition_commands ..> FrameRecorder : «create»
    composition_commands ..> SessionDb : «create»
    composition_commands ..> infrastructure_sessions_recording : «use»
```
