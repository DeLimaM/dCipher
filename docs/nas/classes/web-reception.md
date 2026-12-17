# Package `web/reception`

Routes of `dcipher ingest`: [`protocols.md`](../../protocols.md#13-http-reception).

```mermaid
%% uml packages TB: web/reception
flowchart TB
    application_board["«package»<br/><b>application::board</b>"]
    application_ports["«package»<br/><b>application::ports</b>"]
    application_reception["«package»<br/><b>application::reception</b>"]
    domain_board["«package»<br/><b>domain::board</b>"]
    domain_dating["«package»<br/><b>domain::dating</b>"]
    web_http["«package»<br/><b>web::http</b>"]
    web_reception["«package»<br/><b>web::reception</b>"]
    web_reception -. «import» .-> application_board
    web_reception -. «import» .-> application_ports
    web_reception -. «import» .-> application_reception
    web_reception -. «import» .-> domain_board
    web_reception -. «import» .-> domain_dating
    web_reception -. «import» .-> web_http
```

## The board sends

```mermaid
%% uml classes LR: IngestServer ArchiveController DeviceController HealthController | HttpService CuttingQueue ReceiveArchive SaveBoardStatus ClockRepository Arrival StatusBlock
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class IngestServer {
        +service_actions()
        +server_close()
    }
    class ArchiveController {
        -log: Callable[[str], None]
        +put(request: Request) Response
    }
    class DeviceController {
        +post(request: Request) Response
    }
    class HealthController {
        +get(_: Request) Response
    }
    class HttpService["web::http::HttpService"]
    class CuttingQueue["application::ports::CuttingQueue"] {
        <<interface>>
    }
    class ReceiveArchive["application::reception::ReceiveArchive"]
    class SaveBoardStatus["application::board::SaveBoardStatus"]
    class ClockRepository["application::ports::ClockRepository"] {
        <<interface>>
    }
    class Arrival["domain::dating::Arrival"]
    class StatusBlock["domain::board::StatusBlock"]
    HttpService <|-- IngestServer
    IngestServer --> "1" CuttingQueue : +cutting
    ArchiveController --> "1" ReceiveArchive : -receive_archive
    ArchiveController ..> Arrival : «create»
    DeviceController --> "1" SaveBoardStatus : -save_board_status
    DeviceController ..> StatusBlock : «create»
    HealthController --> "1" ClockRepository : -clock
```

## The board fetches

```mermaid
%% uml classes LR: TableController BoardTable BoardConfigController FirmwareController | PollPlan LiveTable BoardConfigRepository FirmwareRepository
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class TableController {
        +get(request: Request) Response
    }
    class BoardTable {
        <<interface>>
        +etag: str
        +to_json() dict[str, object]
        +to_text() str
    }
    class BoardConfigController {
        +get(request: Request) Response
    }
    class FirmwareController {
        +manifest(request: Request) Response
        +image(_: Request) Response
    }
    class PollPlan["domain::boardtables::PollPlan"]
    class LiveTable["domain::boardtables::LiveTable"]
    class BoardConfigRepository["application::ports::BoardConfigRepository"] {
        <<interface>>
    }
    class FirmwareRepository["application::ports::FirmwareRepository"] {
        <<interface>>
    }
    TableController --> "0..1" BoardTable : -table
    BoardConfigController --> "1" BoardConfigRepository : -settings
    FirmwareController --> "1" FirmwareRepository : -firmware
    BoardTable <|.. PollPlan
    BoardTable <|.. LiveTable
```
