# Package `domain/dating`

When a capture started. Rules: [`dating.md`](../dating.md).

```mermaid
%% uml packages TB: domain/dating
flowchart TB
    domain_dating["«package»<br/><b>domain::dating</b>"]
    domain_recording["«package»<br/><b>domain::recording</b>"]
    domain_dating -. «import» .-> domain_recording
```

## Contents

```mermaid
%% uml classes TB: domain/dating | ArchiveCutter
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class TripTime {
        +start: float
        +approximate: bool
        +source: str
    }
    class TripOrigin {
        +start: float
        +approximate: bool
        +source: str
        +truncated: bool
    }
    class Arrival {
        +boot_id: int
        +uptime_ms: int
        +now: float
        +allows(start: float) bool
    }
    class CaptureFacts {
        +boot_id: int
        +start_uptime_ms: int
        +anchored_start: float | None
        +clock_reading: ClockReading | None
        +duration_s: float
        +of(header, records, arrival) CaptureFacts$
    }
    class ClockCalibration {
        +offset_s: float
        +minutes: int
        +start_of(reading: ClockReading) float
        +updated(reading, when) ClockCalibration
    }
    class domain_dating["dating"] {
        <<module>>
        +date_capture(capture, arrival, calibration) TripTime
        +chain(when, boot_id, previous_boot, previous_end) TripTime
    }
    class ArchiveCutter["domain::cutting::ArchiveCutter"]
    domain_dating ..> TripTime : «create»
    ArchiveCutter ..> CaptureFacts : «use»
    ArchiveCutter --> "1" ClockCalibration : -calibration
    ArchiveCutter ..> domain_dating : «use»
    CaptureFacts ..> Arrival : «use»
```
