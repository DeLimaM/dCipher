# Package `web/reception`

Routes of `dcipher ingest`: [`reception-api.md`](../../protocols/reception-api.md).

```mermaid
%% uml packages TB: web/reception
flowchart TB
    application_board["«package»<br/><b>application::board</b>"]
    application_reception["«package»<br/><b>application::reception</b>"]
    domain_board["«package»<br/><b>domain::board</b>"]
    domain_dating["«package»<br/><b>domain::dating</b>"]
    web_http["«package»<br/><b>web::http</b>"]
    web_reception["«package»<br/><b>web::reception</b>"]
    web_reception -. «import» .-> application_board
    web_reception -. «import» .-> application_reception
    web_reception -. «import» .-> domain_board
    web_reception -. «import» .-> domain_dating
    web_reception -. «import» .-> web_http
```

## The board sends and fetches

```mermaid
%% uml classes LR: web/reception.py BoardTable | ArchiveRepository CuttingQueue ClockRepository BoardConfigRepository FirmwareRepository PollPlan LiveTable
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class web_reception["reception"] {
        <<module>>
        +put_archive(archive, cutting, log, request) Response
        +get_board_config(settings, request) Response
        +get_table(table, error, request) Response
        +post_status(save, request) Response
        +get_firmware_manifest(firmware, request) Response
        +get_firmware_image(firmware, _) Response
        +get_health(clock, _) Response
    }
    class BoardTable {
        <<interface>>
        +etag: str
        +to_json() dict[str, object]
        +to_text() str
    }
    class ArchiveRepository["application::reception::ArchiveRepository"] {
        <<interface>>
    }
    class CuttingQueue["application::reception::CuttingQueue"] {
        <<interface>>
    }
    class ClockRepository["application::reception::ClockRepository"] {
        <<interface>>
    }
    class BoardConfigRepository["application::board::BoardConfigRepository"] {
        <<interface>>
    }
    class FirmwareRepository["application::board::FirmwareRepository"] {
        <<interface>>
    }
    class PollPlan["domain::boardtables::PollPlan"]
    class LiveTable["domain::boardtables::LiveTable"]
    BoardTable <|.. PollPlan
    BoardTable <|.. LiveTable
    web_reception ..> ArchiveRepository : «use»
    web_reception ..> CuttingQueue : «use»
    web_reception ..> ClockRepository : «use»
    web_reception ..> BoardConfigRepository : «use»
    web_reception ..> FirmwareRepository : «use»
```

## The server

```mermaid
%% uml classes LR: IngestServer | HttpService CuttingQueue
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class IngestServer {
        +service_actions()
        +server_close()
    }
    class HttpService["web::http::HttpService"]
    class CuttingQueue["application::reception::CuttingQueue"] {
        <<interface>>
    }
    HttpService <|-- IngestServer
    IngestServer --> "1" CuttingQueue : +cutting
```
