# Package `infrastructure/archive`

Sectors sent by the board, one file per capture. Format: [`protocols.md`](../../protocols.md#11-whole-bus-archive).

```mermaid
%% uml packages TB: infrastructure/archive
flowchart TB
    application_reception["«package»<br/><b>application::reception</b>"]
    infrastructure_archive["«package»<br/><b>infrastructure::archive</b>"]
    infrastructure_files["«package»<br/><b>infrastructure::files</b>"]
    infrastructure_archive -. «import» .-> application_reception
    infrastructure_archive -. «import» .-> infrastructure_files
```

## Contents

```mermaid
%% uml classes TB: infrastructure/archive | ArchiveResult ArchiveFormatError
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class ArchiveState {
        +next: int | None
        +open: str | None
        +size: int
        +session: int
        +gaps: int
        +orphans: int
        +read(path: Path) ArchiveState$
        +save(path: Path)
        +open_capture(name: str, session: int)
        +close_capture()
    }
    class Sector {
        +seq: int
        +session: int
        +flags: int
        +payload: bytes
    }
    class ChunkWriter {
        +write(sectors: list[Sector]) ArchiveResult
    }
    class ArchiveStore {
        +root: Path
        +receive(card, first, body) ArchiveResult
    }
    class infrastructure_archive["archive"] {
        <<module>>
        +parse_chunk(card, first, body) list[Sector]
        +parse_sector(card_id, raw) Sector
    }
    class ArchiveResult["application::reception::ArchiveResult"]
    class ArchiveFormatError["application::reception::ArchiveFormatError"]
    ChunkWriter --> "1" ArchiveState : -state
    ChunkWriter ..> ArchiveResult : «create»
    ArchiveStore ..> ArchiveState : «use»
    ArchiveStore ..> ChunkWriter : «create»
    ArchiveStore ..> infrastructure_archive : «use»
    infrastructure_archive ..> Sector : «create»
    infrastructure_archive ..> ArchiveFormatError : «create»
```
