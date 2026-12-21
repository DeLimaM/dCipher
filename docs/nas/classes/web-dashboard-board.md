# Package `web/dashboard/board`

The "Board" button. States and texts: [`board-status.md`](../../board-status.md).

```mermaid
%% uml packages TB: web/dashboard/board
flowchart TB
    application_board["«package»<br/><b>application::board</b>"]
    domain_board["«package»<br/><b>domain::board</b>"]
    web_dashboard_board["«package»<br/><b>web::dashboard::board</b>"]
    web_http["«package»<br/><b>web::http</b>"]
    web_dashboard_board -. «import» .-> application_board
    web_dashboard_board -. «import» .-> domain_board
    web_dashboard_board -. «import» .-> web_http
```

## From the status to the page

```mermaid
%% uml classes TB: BoardController BoardPresenter | ShowBoardStatus LinkFacts ArchiveFacts BusFacts BoardFacts FirmwareFacts
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class BoardController {
        +get(request: Request) Response
    }
    class BoardPresenter {
        +present(status, upload, now) dict[str, Any]
    }
    class ShowBoardStatus["application::board::ShowBoardStatus"]
    class LinkFacts
    class ArchiveFacts
    class BusFacts
    class BoardFacts
    class FirmwareFacts
    BoardController --> "1" BoardPresenter : -presenter
    BoardController --> "1" ShowBoardStatus : -show_board_status
    BoardPresenter ..> LinkFacts : «create»
    BoardPresenter ..> ArchiveFacts : «create»
    BoardPresenter ..> BusFacts : «create»
    BoardPresenter ..> BoardFacts : «create»
    BoardPresenter ..> FirmwareFacts : «create»
```

## One class per section

```mermaid
%% uml classes LR: LinkFacts ArchiveFacts BusFacts BoardFacts FirmwareFacts Fact DelayText | NextWakeUp
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class LinkFacts {
        +facts() list[Fact]
    }
    class ArchiveFacts {
        +megabytes(sectors: int) str$
        +facts() list[Fact]
    }
    class BusFacts {
        +facts() list[Fact]
    }
    class BoardFacts {
        +facts() list[Fact]
    }
    class FirmwareFacts {
        +facts() list[Fact]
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
    class DelayText {
        +ago(seconds: float | None) str$
        +lasting(seconds: float) str$
        +ahead(seconds: float) str$
    }
    class NextWakeUp["domain::board::NextWakeUp"]
    LinkFacts ..> Fact : «create»
    LinkFacts ..> DelayText : «use»
    LinkFacts ..> NextWakeUp : «use»
    ArchiveFacts ..> Fact : «create»
    ArchiveFacts ..> DelayText : «use»
    BusFacts ..> Fact : «create»
    BoardFacts ..> Fact : «create»
    FirmwareFacts ..> Fact : «create»
```
