# Package `domain/board`

State of the board, its faults, its last upload, its next wake-up.

```mermaid
%% uml packages TB: domain/board
flowchart TB
    domain_board["«package»<br/><b>domain::board</b>"]
```

It imports no other package.

## Classes

```mermaid
%% uml classes TB: BoardStatus BoardState BoardAlert StatusBlock NextWakeUp UploadRun WakeRecord
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class BoardStatus {
        +arriving(message, now) BoardStatus$
        +reception_date: str
        +reception_time: float | None
        +phase: str
        +unsent_sectors: int
        +reports_memory: bool
        +alert: BoardAlert | None
        +starts_new_boot(previous) bool
        +age(now: float) float | None
        +state(now: float) BoardState
    }
    class BoardState {
        <<enumeration>>
        NEVER
        UPLOADING
        ALERT
        WAITING
        OK
    }
    class BoardAlert {
        <<enumeration>>
        ARCHIVE_FAILED
        WRITE_ERRORS
        OVERWRITTEN
        RECORDS_LOST
        BUS_OFF
        FRAMES_DROPPED
    }
    class StatusBlock {
        +values: dict[str, Any]
        +of(value: Any) StatusBlock$
        +get(key: str, default: Any) Any
        +block(key: str) StatusBlock
        +count(key: str) int
        +has_count(key: str) bool
        +only(keys: Iterable[str]) StatusBlock
        +without() StatusBlock
        +with_fields() StatusBlock
    }
    class NextWakeUp {
        +earliest: float
        +latest: float
        +missed: int
        +low_battery_mv: int | None
        +after(status, now) NextWakeUp | None$
        +is_exact: bool
    }
    class UploadRun {
        +started: float
        +ended: float
        +sent_sectors: int
        +left_sectors: int
        +network: str
        +latest(statuses) UploadRun | None$
    }
    class WakeRecord {
        +sent_in(message) list[WakeRecord]$
        +is_readable: bool
        +has_boot: bool
        +boot: int
        +sequence: int
        +is_complete: bool
        +replaces(kept: WakeRecord) bool
        +dated(received, kept) WakeRecord
    }
    BoardStatus ..> BoardState : «use»
    BoardStatus ..> BoardAlert : «use»
    BoardStatus --> "1" StatusBlock : +content
    WakeRecord --> "1" StatusBlock : +content
    NextWakeUp ..> BoardStatus : «use»
    UploadRun ..> BoardStatus : «use»
```

## Served to the board

```mermaid
%% uml classes LR: BoardConfig FirmwareImage | BoardConfigFile FirmwareFile
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class BoardConfig {
        +etag: str
        +text: str
    }
    class FirmwareImage {
        +version: str
        +data: bytes
        +sha256: str
        +manifest: str
        +etag: str
    }
    class BoardConfigFile["infrastructure::board::BoardConfigFile"]
    class FirmwareFile["infrastructure::board::FirmwareFile"]
    BoardConfigFile --> "0..1" BoardConfig : -config
    FirmwareFile --> "0..1" FirmwareImage : -image
```
