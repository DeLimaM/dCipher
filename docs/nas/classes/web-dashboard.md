# Package `web/dashboard`

Routes of `dcipher dash`: [`dashboard-api.md`](../../protocols/dashboard-api.md).

```mermaid
%% uml packages TB: web/dashboard
flowchart TB
    application_answers["«package»<br/><b>application::answers</b>"]
    application_board["«package»<br/><b>application::board</b>"]
    application_trips["«package»<br/><b>application::trips</b>"]
    domain_analysis["«package»<br/><b>domain::analysis</b>"]
    domain_board["«package»<br/><b>domain::board</b>"]
    domain_decoding["«package»<br/><b>domain::decoding</b>"]
    domain_signals["«package»<br/><b>domain::signals</b>"]
    domain_trips["«package»<br/><b>domain::trips</b>"]
    web_dashboard["«package»<br/><b>web::dashboard</b>"]
    web_http["«package»<br/><b>web::http</b>"]
    web_dashboard -. «import» .-> application_answers
    web_dashboard -. «import» .-> application_board
    web_dashboard -. «import» .-> application_trips
    web_dashboard -. «import» .-> domain_analysis
    web_dashboard -. «import» .-> domain_board
    web_dashboard -. «import» .-> domain_decoding
    web_dashboard -. «import» .-> domain_signals
    web_dashboard -. «import» .-> domain_trips
    web_dashboard -. «import» .-> web_http
```

## Requests

```mermaid
%% uml classes TB: TripRoutes web/dashboard/routes.py InterfaceFiles | TripLibrary TripAnswers FolderFiles ResponseCache
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class TripRoutes {
        +routes() list[Route]
        +get_list(request: Request) Response
        +get_all_trips(_: Request) Response
        +get_trip(request: Request) Response
    }
    class web_dashboard_routes["dashboard::routes"] {
        <<module>>
        +static_routes(files, memory) list[Route]
        +get_health(request: Request) Response
    }
    class InterfaceFiles {
        <<interface>>
        +version(name: str) tuple[int, int]
        +read(name: str) bytes
    }
    class TripLibrary["application::trips::TripLibrary"] {
        <<interface>>
    }
    class TripAnswers
    class FolderFiles["infrastructure::files::FolderFiles"]
    class ResponseCache["web::http::ResponseCache"]
    TripRoutes --> "1" TripLibrary : -trips
    TripRoutes --> "1" TripAnswers : -answers
    InterfaceFiles <|.. FolderFiles
    web_dashboard_routes ..> ResponseCache : «use»
```

## Answers, computed once

```mermaid
%% uml classes LR: TripAnswers web/dashboard/answers.py | TripLibrary ResponseCache web/dashboard/presenters.py
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class TripAnswers {
        +of_trip(trip, kind) Response
        +of_window(trip, start, end) Response
        +of_all(trips: TripList) Response
    }
    class web_dashboard_answers["dashboard::answers"] {
        <<module>>
        +render(value) RenderedAnswer
        +render_trip(trip, decoded, defs) dict[str, RenderedAnswer]
        +render_overview(trips, library) RenderedAnswer
    }
    class TripLibrary["application::trips::TripLibrary"] {
        <<interface>>
    }
    class ResponseCache["web::http::ResponseCache"]
    class web_dashboard_presenters["dashboard::presenters"] {
        <<module>>
    }
    TripAnswers ..> web_dashboard_answers : «use»
    TripAnswers --> "1" TripLibrary : -library
    TripAnswers --> "1" ResponseCache : -memory
    TripAnswers ..> web_dashboard_presenters : «use»
    web_dashboard_answers ..> web_dashboard_presenters : «use»
```

## From a result to its JSON

```mermaid
%% uml classes LR: web/dashboard/presenters.py | TripData TripEvents TripStats AllTrips
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class web_dashboard_presenters["dashboard::presenters"] {
        <<module>>
        +present_heat_map(heat_map) dict[str, object]
        +present_stats(stats) dict[str, object]
        +present_row(row, t0) dict[str, object]
        +present_data(data) dict[str, object]
        +present_curve(curve, t0) dict[str, object]
        +present_events(events) dict[str, object]
        +present_all_trips(total) dict[str, object]
    }
    class TripData["application::answers::TripData"]
    class TripEvents["application::answers::TripEvents"]
    class TripStats["application::answers::TripStats"]
    class AllTrips["domain::analysis::AllTrips"]
    web_dashboard_presenters ..> TripData : «use»
    web_dashboard_presenters ..> TripEvents : «use»
    web_dashboard_presenters ..> TripStats : «use»
    web_dashboard_presenters ..> AllTrips : «use»
```

## The "Board" button

```mermaid
%% uml classes LR: web/dashboard/board_page.py Fact | BoardStatus UploadRun NextWakeUp BoardStatusRepository UploadHistory
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class web_dashboard_board_page["dashboard::board_page"] {
        <<module>>
        +ago(seconds: float | None) str
        +lasting(seconds: float) str
        +ahead(seconds: float) str
        +megabytes(sectors: int) str
        +archive_facts(status, upload, now) list[Fact]
        +board_facts(content) list[Fact]
        +bus_facts(status: BoardStatus) list[Fact]
        +firmware_facts(content) list[Fact]
        +link_facts(status, now) list[Fact]
        +present_board(status, upload, now) dict[str, Any]
        +get_board(last_status, uploads, request) Response
    }
    class Fact {
        +section: str
        +label: str
        +value: str
        +alert: bool | None
        +tip: str | None
        +times: dict[str, float] | None
        +to_json() dict[str, Any]
    }
    class BoardStatus["domain::board::BoardStatus"]
    class UploadRun["domain::board::UploadRun"]
    class NextWakeUp["domain::board::NextWakeUp"]
    class BoardStatusRepository["application::board::BoardStatusRepository"] {
        <<interface>>
    }
    class UploadHistory["application::board::UploadHistory"] {
        <<interface>>
    }
    web_dashboard_board_page ..> Fact : «create»
    web_dashboard_board_page ..> NextWakeUp : «use»
    BoardStatusRepository ..> BoardStatus : «use»
    UploadHistory ..> UploadRun : «use»
    web_dashboard_board_page ..> BoardStatusRepository : «use»
    web_dashboard_board_page ..> UploadHistory : «use»
```

States and texts: [`board-status.md`](../../board-status.md).
