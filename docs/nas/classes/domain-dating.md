# Package `domain/dating`

When a capture started. Rules: [`dating.md`](../dating.md).

```mermaid
%% uml packages TB: domain/dating
flowchart TB
    domain_dating["«package»<br/><b>domain::dating</b>"]
    domain_trip["«package»<br/><b>domain::trip</b>"]
    domain_dating -. «import» .-> domain_trip
```

## The sources, asked in order

```mermaid
%% uml classes TB: TripDater DatingSource AnchorDating SameBootDating VehicleClockDating ReceptionDating | DateCapture
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class TripDater {
        +date(trip: Trip, arrival: Arrival) TripTime
    }
    class DatingSource {
        <<interface>>
        +date(trip, arrival) TripTime | None
    }
    class AnchorDating {
        +date(trip, arrival) TripTime | None$
    }
    class SameBootDating {
        +date(trip, arrival) TripTime | None$
    }
    class VehicleClockDating {
        +date(trip, arrival) TripTime | None
    }
    class ReceptionDating {
        +date(trip: Trip, arrival: Arrival) TripTime$
    }
    class DateCapture["application::reception::DateCapture"]
    TripDater --> "*" DatingSource : -sources
    TripDater ..> AnchorDating : «create»
    TripDater ..> SameBootDating : «create»
    TripDater ..> VehicleClockDating : «create»
    TripDater *--> "1" ReceptionDating : -last_resort
    DatingSource <|.. AnchorDating
    DatingSource <|.. SameBootDating
    DatingSource <|.. VehicleClockDating
    DatingSource <|.. ReceptionDating
    DateCapture ..> TripDater : «create»
```

## What they compare

```mermaid
%% uml classes LR: Arrival ClockCalibration CaptureChaining | VehicleClockDating SameBootDating CaptureStore
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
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
    class CaptureChaining {
        +chain(boot_id, when) TripTime
    }
    class VehicleClockDating
    class SameBootDating
    class CaptureStore["infrastructure::captures::CaptureStore"]
    VehicleClockDating --> "0..1" ClockCalibration : -calibration
    CaptureStore ..> Arrival : «create»
    CaptureStore ..> CaptureChaining : «create»
    SameBootDating ..> Arrival : «use»
```
