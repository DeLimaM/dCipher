# Package `composition`

Builds the objects of the two services and wires them together.

## The commands

```mermaid
%% uml classes LR: composition/commands.py | composition/dashboard_app.py composition/reception_app.py composition/recorded_trips.py
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class composition_commands["composition::commands"] {
        <<module>>
        +read_token(path: Path) str
        +cmd_ingest(args: argparse.Namespace) int
        +cmd_build(args: argparse.Namespace) int
        +cmd_candump(args: argparse.Namespace) int
        +cmd_screenlog(args: argparse.Namespace) int
        +cmd_dash(args: argparse.Namespace) int
        +add_commands(sub: Subparsers)
    }
    class composition_dashboard_app["composition::dashboard_app"] {
        <<module>>
    }
    class composition_reception_app["composition::reception_app"] {
        <<module>>
    }
    class composition_recorded_trips["composition::recorded_trips"] {
        <<module>>
    }
    composition_commands ..> composition_dashboard_app : «use»
    composition_commands ..> composition_reception_app : «use»
    composition_commands ..> composition_recorded_trips : «use»
```

## The trips, shared by both services

```mermaid
%% uml classes LR: composition/recorded_trips.py | TripFolder TripMaker web/dashboard/answers.py
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class composition_recorded_trips["composition::recorded_trips"] {
        <<module>>
        +modules_among(code) list[Path]
        +code_of(module: Path) bytes
        +version_of(defs: Definitions) str
        +trip_folder(sessions, defs) TripFolder
        +trip_maker(library, defs) TripMaker
        +make_overview(library: TripFolder)
    }
    class TripFolder["infrastructure::library::TripFolder"]
    class TripMaker["application::trips::TripMaker"]
    class web_dashboard_answers["dashboard::answers"] {
        <<module>>
    }
    composition_recorded_trips ..> TripFolder : «create»
    composition_recorded_trips ..> TripMaker : «create»
    composition_recorded_trips ..> web_dashboard_answers : «use»
```

## The data folder of the reception

```mermaid
%% uml classes LR: ReceptionStorage | ArchiveStore ClockCalibrationFile CutLedgerFolder ArchiveToTrips BackgroundTrips TripFolder TripMaker
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class ReceptionStorage {
        +root: Path
        +defs: Definitions
    }
    class ArchiveStore["infrastructure::archive::ArchiveStore"]
    class ClockCalibrationFile["infrastructure::board::ClockCalibrationFile"]
    class CutLedgerFolder["infrastructure::ledger::CutLedgerFolder"]
    class ArchiveToTrips["application::trips::ArchiveToTrips"]
    class BackgroundTrips["infrastructure::background::BackgroundTrips"]
    class TripFolder["infrastructure::library::TripFolder"]
    class TripMaker["application::trips::TripMaker"]
    ReceptionStorage *--> "1" ArchiveStore : +archive
    ReceptionStorage *--> "1" ClockCalibrationFile : +clock
    ReceptionStorage ..> CutLedgerFolder : «create»
    ReceptionStorage ..> ArchiveToTrips : «create»
    ReceptionStorage *--> "1" BackgroundTrips : +trips
    ArchiveToTrips ..> TripMaker : «use»
```

## `dcipher ingest`

```mermaid
%% uml classes LR: composition/reception_app.py | HttpService ReceptionStorage web/reception.py application/board.py
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class composition_reception_app["composition::reception_app"] {
        <<module>>
        +board_access(board_token, allow_from) Access
        +reception_server(address, access, storage, settings) HttpService
    }
    class HttpService["web::http::HttpService"]
    class ReceptionStorage
    class web_reception["reception"] {
        <<module>>
    }
    class application_board["board"] {
        <<module>>
    }
    composition_reception_app ..> HttpService : «create»
    composition_reception_app ..> application_board : «use»
    composition_reception_app ..> ReceptionStorage : «use»
```

## `dcipher dash`

```mermaid
%% uml classes LR: composition/dashboard_app.py | HttpService TripRoutes TripAnswers web/dashboard/board_page.py web/dashboard/routes.py
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class composition_dashboard_app["composition::dashboard_app"] {
        <<module>>
        +dashboard_access(host, extra_hosts, allow_from) Access
        +dashboard_server(address, access, sessions, defs, board_status, static) HttpService
    }
    class HttpService["web::http::HttpService"]
    class TripRoutes["web::dashboard::TripRoutes"]
    class TripAnswers["web::dashboard::TripAnswers"]
    class web_dashboard_board_page["dashboard::board_page"] {
        <<module>>
    }
    class web_dashboard_routes["dashboard::routes"] {
        <<module>>
    }
    composition_dashboard_app ..> HttpService : «create»
    composition_dashboard_app ..> TripRoutes : «create»
    composition_dashboard_app ..> TripAnswers : «create»
    composition_dashboard_app ..> web_dashboard_board_page : «use»
    composition_dashboard_app ..> web_dashboard_routes : «use»
```
