# Package `infrastructure/board`

Files about the board: status, journals, settings, firmware.

```mermaid
%% uml packages TB: infrastructure/board
flowchart TB
    domain_board["«package»<br/><b>domain::board</b>"]
    domain_dating["«package»<br/><b>domain::dating</b>"]
    infrastructure_board["«package»<br/><b>infrastructure::board</b>"]
    infrastructure_files["«package»<br/><b>infrastructure::files</b>"]
    infrastructure_board -. «import» .-> domain_board
    infrastructure_board -. «import» .-> domain_dating
    infrastructure_board -. «import» .-> infrastructure_files
```

## Journals, one line per event

```mermaid
%% uml classes TB: BootJournal HeapJournal WakeJournal | JsonLinesFile UploadRun WakeRecord
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class BootJournal {
        +add(status: BoardStatus)
    }
    class HeapJournal {
        +add(status: BoardStatus)
        +last_upload() UploadRun | None
    }
    class WakeJournal {
        +save(records, received) int | None
    }
    class JsonLinesFile["infrastructure::files::JsonLinesFile"]
    class UploadRun["domain::board::UploadRun"]
    class WakeRecord["domain::board::WakeRecord"]
    BootJournal *--> "1" JsonLinesFile : -file
    HeapJournal *--> "1" JsonLinesFile : -file
    HeapJournal ..> UploadRun : «use»
    WakeJournal *--> "1" JsonLinesFile : -file
    WakeJournal ..> WakeRecord : «create»
```

## Last status

```mermaid
%% uml classes LR: DeviceStatusFile | AtomicFile BoardStatus
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class DeviceStatusFile {
        +path: Path
        +read() BoardStatus | None
        +save(status: BoardStatus)
    }
    class AtomicFile["infrastructure::files::AtomicFile"]
    class BoardStatus["domain::board::BoardStatus"]
    DeviceStatusFile ..> AtomicFile : «create»
    DeviceStatusFile ..> BoardStatus : «create»
```

## Last calibration of the vehicle clock

```mermaid
%% uml classes LR: ClockCalibrationFile | AtomicFile ClockCalibration
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class ClockCalibrationFile {
        +path: Path
        +read() ClockCalibration
        +save(calibration: ClockCalibration)
    }
    class AtomicFile["infrastructure::files::AtomicFile"]
    class ClockCalibration["domain::dating::ClockCalibration"]
    ClockCalibrationFile ..> AtomicFile : «create»
    ClockCalibrationFile ..> ClockCalibration : «create»
```

## Settings

```mermaid
%% uml classes TB: BoardConfigFile BoardConfigWriter BoardEnvParser BoardConfigError | BoardConfig
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class BoardConfigFile {
        +current() tuple[BoardConfig | None, str]
    }
    class BoardConfigWriter {
        +write(values: dict[str, str]) BoardConfig
    }
    class BoardEnvParser {
        +parse(text: str) dict[str, str]$
    }
    class BoardConfigError
    class BoardConfig["domain::board::BoardConfig"]
    BoardConfigFile *--> "1" BoardConfigWriter : -writer
    BoardConfigFile ..> BoardEnvParser : «use»
    BoardConfigFile ..> BoardConfigError : «use»
    BoardConfigFile --> "0..1" BoardConfig : -config
    BoardConfigWriter ..> BoardConfigError : «create»
    BoardConfigWriter ..> BoardConfig : «create»
    BoardEnvParser ..> BoardConfigError : «create»
```

## Firmware

```mermaid
%% uml classes LR: FirmwareFile FirmwareParser FirmwareError | FirmwareImage
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class FirmwareFile {
        +current() tuple[FirmwareImage | None, str]
    }
    class FirmwareParser {
        +parse(data: bytes) FirmwareImage$
    }
    class FirmwareError
    class FirmwareImage["domain::board::FirmwareImage"]
    FirmwareFile ..> FirmwareParser : «use»
    FirmwareFile ..> FirmwareError : «use»
    FirmwareFile --> "0..1" FirmwareImage : -image
    FirmwareParser ..> FirmwareError : «create»
    FirmwareParser ..> FirmwareImage : «create»
```
