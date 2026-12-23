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
%% uml classes TB: domain/dating | ReceptionStorage CaptureStore
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class TripTime {
        +start: float
        +approximate: bool
        +source: str
    }
    class Arrival {
        +boot_id: int
        +uptime_ms: int
        +now: float
        +allows(start: float) bool
    }
    class ClockCalibration {
        +offset_s: float
        +minutes: int
        +start_of(reading: ClockReading) float
        +updated(reading, when) ClockCalibration
    }
    class domain_dating["dating"] {
        <<module>>
        +date_trip(trip, arrival, calibration) TripTime
        +chain(when, boot_id, previous_boot, previous_end) TripTime
    }
    class ReceptionStorage["composition::ReceptionStorage"]
    class CaptureStore["infrastructure::captures::CaptureStore"]
    domain_dating ..> TripTime : «create»
    ReceptionStorage ..> domain_dating : «use»
    CaptureStore ..> Arrival : «create»
    CaptureStore ..> domain_dating : «use»
    domain_dating ..> ClockCalibration : «use»
```
