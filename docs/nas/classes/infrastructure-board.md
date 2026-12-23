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

## Last status, last calibration of the vehicle clock

```mermaid
%% uml classes LR: DeviceStatusFile ClockCalibrationFile | BoardStatus ClockCalibration infrastructure/files.py
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class DeviceStatusFile {
        +path: Path
        +read() BoardStatus | None
        +save(status: BoardStatus)
    }
    class ClockCalibrationFile {
        +path: Path
        +read() ClockCalibration
        +save(calibration: ClockCalibration)
    }
    class BoardStatus["domain::board::BoardStatus"]
    class ClockCalibration["domain::dating::ClockCalibration"]
    class infrastructure_files["files"] {
        <<module>>
    }
    DeviceStatusFile ..> BoardStatus : «create»
    DeviceStatusFile ..> infrastructure_files : «use»
    ClockCalibrationFile ..> ClockCalibration : «create»
    ClockCalibrationFile ..> infrastructure_files : «use»
```

## Settings

```mermaid
%% uml classes TB: BoardConfigFile infrastructure/board/settings.py BoardConfigError | BoardConfig WatchedFile
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class BoardConfigFile {
        +path: Path | None
        +current() tuple[BoardConfig | None, str]
    }
    class infrastructure_board_settings["board::settings"] {
        <<module>>
        +parse_board_env(text: str) dict[str, str]
        +write_board_config(values, secret) BoardConfig
    }
    class BoardConfigError
    class BoardConfig["domain::board::BoardConfig"]
    class WatchedFile["infrastructure::files::WatchedFile"]
    BoardConfigFile ..> infrastructure_board_settings : «use»
    BoardConfigFile ..> WatchedFile : «create»
    infrastructure_board_settings ..> BoardConfigError : «create»
    infrastructure_board_settings ..> BoardConfig : «create»
```

## Firmware

```mermaid
%% uml classes LR: FirmwareFile infrastructure/board/firmware.py FirmwareError | FirmwareImage WatchedFile
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class FirmwareFile
    class infrastructure_board_firmware["board::firmware"] {
        <<module>>
        +parse_firmware(data: bytes) FirmwareImage
    }
    class FirmwareError
    class FirmwareImage["domain::board::FirmwareImage"]
    class WatchedFile["infrastructure::files::WatchedFile"]
    FirmwareFile ..> infrastructure_board_firmware : «use»
    infrastructure_board_firmware ..> FirmwareError : «create»
    infrastructure_board_firmware ..> FirmwareImage : «create»
```
