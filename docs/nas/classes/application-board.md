# Package `application/board`

Keeps the status of the board, and gives it back.

```mermaid
%% uml packages TB: application/board
flowchart TB
    application_board["«package»<br/><b>application::board</b>"]
    application_ports["«package»<br/><b>application::ports</b>"]
    domain_board["«package»<br/><b>domain::board</b>"]
    application_board -. «import» .-> application_ports
    application_board -. «import» .-> domain_board
```

## Classes

```mermaid
%% uml classes TB: application/board | BoardStatusRepository BoardJournal WakeRepository UploadHistory BoardStatus WakeRecord
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class SaveBoardStatus {
        +execute(message, now) int | None
    }
    class ShowBoardStatus {
        +execute() tuple[BoardStatus | None, UploadRun | None]
    }
    class BoardStatusRepository["application::ports::BoardStatusRepository"] {
        <<interface>>
    }
    class BoardJournal["application::ports::BoardJournal"] {
        <<interface>>
    }
    class WakeRepository["application::ports::WakeRepository"] {
        <<interface>>
    }
    class UploadHistory["application::ports::UploadHistory"] {
        <<interface>>
    }
    class BoardStatus["domain::board::BoardStatus"]
    class WakeRecord["domain::board::WakeRecord"]
    SaveBoardStatus --> "1" BoardStatusRepository : -last_status
    SaveBoardStatus --> "1" BoardJournal : -boots
    SaveBoardStatus --> "1" BoardJournal : -memory
    SaveBoardStatus --> "1" WakeRepository : -wakes
    SaveBoardStatus ..> BoardStatus : «use»
    SaveBoardStatus ..> WakeRecord : «use»
    ShowBoardStatus --> "1" BoardStatusRepository : -last_status
    ShowBoardStatus --> "1" UploadHistory : -uploads
```
