# Package `infrastructure/archive`

Sectors sent by the board, one file per capture. Format: [`archive-format.md`](../../protocols/archive-format.md).

```mermaid
%% uml packages TB: infrastructure/archive
flowchart TB
    application_reception["«package»<br/><b>application::reception</b>"]
    domain_dating["«package»<br/><b>domain::dating</b>"]
    infrastructure_archive["«package»<br/><b>infrastructure::archive</b>"]
    infrastructure_files["«package»<br/><b>infrastructure::files</b>"]
    infrastructure_tripformat["«package»<br/><b>infrastructure::tripformat</b>"]
    infrastructure_archive -. «import» .-> application_reception
    infrastructure_archive -. «import» .-> domain_dating
    infrastructure_archive -. «import» .-> infrastructure_files
    infrastructure_archive -. «import» .-> infrastructure_tripformat
```

## Contents

```mermaid
%% uml classes TB: infrastructure/archive | ArchiveResult ArchiveFormatError Arrival TripReader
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
    class StoredCapture
    class ChunkWriter {
        +write(sectors: list[Sector]) ArchiveResult
    }
    class ArchiveStore {
        +root: Path
        +receive(card, first, body, arrival) ArchiveResult
        +cards() list[str]
        +captures(card, since) list[StoredCapture]
    }
    class infrastructure_archive["archive"] {
        <<module>>
        +parse_chunk(card, first, body) list[Sector]
        +parse_sector(card_id, raw) Sector
        +arrival_path(capture: Path) Path
    }
    class ArchiveResult["application::reception::ArchiveResult"]
    class ArchiveFormatError["application::reception::ArchiveFormatError"]
    class Arrival["domain::dating::Arrival"]
    class TripReader["infrastructure::tripformat::TripReader"]
    TripReader <|-- StoredCapture
    ChunkWriter --> "1" ArchiveState : -state
    ChunkWriter ..> infrastructure_archive : «use»
    ChunkWriter ..> ArchiveResult : «create»
    ChunkWriter --> "1" Arrival : -arrival
    ArchiveStore ..> ArchiveState : «use»
    ArchiveStore ..> StoredCapture : «create»
    ArchiveStore ..> ChunkWriter : «create»
    ArchiveStore ..> infrastructure_archive : «use»
    infrastructure_archive ..> Sector : «create»
    infrastructure_archive ..> ArchiveFormatError : «create»
    infrastructure_archive ..> Arrival : «create»
```
