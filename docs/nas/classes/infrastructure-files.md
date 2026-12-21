# Package `infrastructure/files`

Files written without ever being left half done.

```mermaid
%% uml packages TB: infrastructure/files
flowchart TB
    infrastructure_files["«package»<br/><b>infrastructure::files</b>"]
```

It imports no other package.

## Classes

```mermaid
%% uml classes LR: infrastructure/files | InterfaceFiles
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class AtomicFile {
        +path: Path
        +write(content: bytes)
    }
    class FolderFiles {
        +version(name: str) tuple[int, int]
        +read(name: str) bytes
    }
    class JsonLinesFile {
        +path: Path
        +read() list[dict[str, Any]]
        +read_end(size: int) list[dict[str, Any]]
        +add(value: dict[str, Any])
        +replace(values: list[dict[str, Any]])
    }
    class InterfaceFiles["web::dashboard::InterfaceFiles"] {
        <<interface>>
    }
    InterfaceFiles <|.. FolderFiles
    JsonLinesFile ..> AtomicFile : «create»
```
