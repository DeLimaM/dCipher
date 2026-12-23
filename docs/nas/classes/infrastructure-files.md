# Package `infrastructure/files`

Files written without ever being left half done, or read again when they change. It imports no other package.

## Contents

```mermaid
%% uml classes LR: infrastructure/files | InterfaceFiles BoardConfigFile FirmwareFile
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class FolderFiles {
        +version(name: str) tuple[int, int]
        +read(name: str) bytes
    }
    class WatchedFile {
        -parse: Callable[[bytes], T]
        -refused: Callable[[str], None]
        +current() tuple[T | None, str]
    }
    class JsonLinesFile {
        +path: Path
        +read() list[dict[str, Any]]
        +read_end(size: int) list[dict[str, Any]]
        +add(value: dict[str, Any])
        +replace(values: list[dict[str, Any]])
    }
    class infrastructure_files["files"] {
        <<module>>
        +write_atomically(path, content)
    }
    class InterfaceFiles["web::dashboard::InterfaceFiles"] {
        <<interface>>
    }
    class BoardConfigFile["infrastructure::board::BoardConfigFile"]
    class FirmwareFile["infrastructure::board::FirmwareFile"]
    InterfaceFiles <|.. FolderFiles
    JsonLinesFile ..> infrastructure_files : «use»
    BoardConfigFile ..> WatchedFile : «create»
```
