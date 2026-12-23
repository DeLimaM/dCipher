# Package `application/board`

Keeps the status of the board.

```mermaid
%% uml packages TB: application/board
flowchart TB
    application_board["«package»<br/><b>application::board</b>"]
    domain_board["«package»<br/><b>domain::board</b>"]
    application_board -. «import» .-> domain_board
```

## Saving a status

```mermaid
%% uml classes TB: application/board.py | BoardStatus WakeRecord StatusBlock
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class application_board["board"] {
        <<module>>
        +save_board_status(message, now, wakes, boots, memory, last_status) int | None
    }
    class BoardStatus["domain::board::BoardStatus"]
    class WakeRecord["domain::board::WakeRecord"]
    class StatusBlock["domain::board::StatusBlock"]
    application_board ..> BoardStatus : «use»
    application_board ..> WakeRecord : «use»
    application_board ..> StatusBlock : «use»
```

## What it needs from the outside, and who provides it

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
```
