# Package `infrastructure/archive`

Sectors sent by the board, one file per capture. Format: [`protocols.md`](../../protocols.md#11-whole-bus-archive).

```mermaid
%% uml packages TB: infrastructure/archive
flowchart TB
    application_ports["«package»<br/><b>application::ports</b>"]
    infrastructure_archive["«package»<br/><b>infrastructure::archive</b>"]
    infrastructure_files["«package»<br/><b>infrastructure::files</b>"]
    infrastructure_archive -. «import» .-> application_ports
    infrastructure_archive -. «import» .-> infrastructure_files
```

## Classes

```mermaid
%% uml classes TB: infrastructure/archive | ArchiveResult ArchiveFormatError AtomicFile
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
    class ArchiveStore {
        +root: Path
        +receive(card, first, body) ArchiveResult
    }
    class ChunkWriter {
        +write(sectors: list[Sector]) ArchiveResult
    }
    class Sector {
        +seq: int
        +session: int
        +flags: int
        +payload: bytes
    }
    class SectorParser {
        +of_card(card: str) SectorParser$
        +parse_chunk(first, body) list[Sector]
        +parse(raw: bytes) Sector
    }
    class ArchiveResult["application::ports::ArchiveResult"]
    class ArchiveFormatError["application::ports::ArchiveFormatError"]
    class AtomicFile["infrastructure::files::AtomicFile"]
    ArchiveState ..> AtomicFile : «create»
    ArchiveStore ..> ArchiveState : «use»
    ArchiveStore ..> ChunkWriter : «create»
    ArchiveStore ..> SectorParser : «use»
    ChunkWriter --> "1" ArchiveState : -state
    ChunkWriter ..> ArchiveResult : «create»
    SectorParser ..> Sector : «create»
    SectorParser ..> ArchiveFormatError : «create»
```
