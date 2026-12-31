# Package `domain/trips`

A trip: what the board recorded (`domain/recording`), where it is cut (`domain/cutting`), how it is described
(`domain/trips`).

## Recording

```mermaid
%% uml classes TB: domain/recording
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class ClockReading {
        +ms: int
        +minutes: int
    }
    class TripFrame {
        +ms: int
        +can_id: int
        +data: bytes
        +clock_reading: ClockReading | None
    }
    class TripEvent {
        +ms: int
        +kind: str
        +detail: str
        +anchored_start: float | None
    }
    class RecordingHeader {
        +mode: str
        +boot_id: int
        +session: int
        +start_uptime_ms: int
        +firmware: str
    }
    TripFrame ..> ClockReading : «create»
```

## Cutting

Rules: [`cutting.md`](../cutting.md).

```mermaid
%% uml packages TB: domain/cutting
flowchart TB
    domain_cutting["«package»<br/><b>domain::cutting</b>"]
    domain_dating["«package»<br/><b>domain::dating</b>"]
    domain_recording["«package»<br/><b>domain::recording</b>"]
    domain_cutting -. «import» .-> domain_dating
    domain_cutting -. «import» .-> domain_recording
```

```mermaid
%% uml classes TB: domain/cutting | TripTime ClockCalibration domain/dating.py
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class Cut {
        +started: bool
        +ts: float
    }
    class TripCutter {
        +in_trip: bool
        +last_engine: float
        +last_ts: float
        +stop() Cut | None
        +goes_on(when: TripTime) bool
        +feed(ts, can_id, data) list[Cut]
    }
    class ArchivedCapture {
        <<interface>>
        +name: str
        +header: RecordingHeader
        +arrival: Arrival
        +truncated: bool
    }
    class TripSpan {
        +key: str
        +end: float
        +header: RecordingHeader
        +origin: TripOrigin
        +goes_on_in(key: str) bool
        +records() Iterator[TripFrame | TripEvent]
    }
    class ResumePoint {
        +capture: str
    }
    class ArchiveCutter {
        +cut(captures, resume)
    }
    class TripTime["domain::dating::TripTime"]
    class ClockCalibration["domain::dating::ClockCalibration"]
    class domain_dating["dating"] {
        <<module>>
    }
    TripCutter ..> Cut : «create»
    TripSpan --> "*" ArchivedCapture : +captures
    TripSpan --> "1" TripTime : +when
    ResumePoint --> "1" TripTime : +when
    ArchiveCutter *--> "1" TripCutter : -cutter
    ArchiveCutter --> "*" TripSpan : +spans
    ArchiveCutter --> "0..1" ResumePoint : +resume
    ArchiveCutter --> "1" ClockCalibration : -calibration
    ArchiveCutter ..> domain_dating : «use»
```

## The list of trips

```mermaid
%% uml classes LR: TripList TripDescription Silence TripSummary domain/trips.py
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class TripList {
        +find(session_id) TripDescription | None
        +driven() TripList
    }
    class TripDescription {
        +id: str
        +started: str
        +ended: str
        +defs_version: str
        +samples: int
        +events: int
        +t0: float | None
        +t1: float | None
        +duration_s: float
        +distance_km: float
        +top_speed: float | None
        +l100: float | None
        +eco: str | None
        +coolant_start: float | None
        +kind: str
        +seen: list[str]
        +revision: str
        +start: float
        +end: float
        +window(from_s, to_s) tuple[float, float]
        +to_json() dict[str, object]
    }
    class Silence {
        +kind: str
        +request: str | None
        +signal: str | None
        +start: float
        +end: float | None
        +to_json() dict[str, object]
    }
    class TripSummary {
        +distance_km: float
        +top_speed: float | None
        +l100: float | None
        +eco: str | None
        +coolant_start: float | None
    }
    class domain_trips["trips"] {
        <<module>>
        +kind_of(distance_km, samples) str
    }
    TripDescription --> "*" Silence : +silenced
    TripList ..> TripDescription : «use»
```

## What a recording holds

```mermaid
%% uml classes LR: TripDiagnostics LoggedEvent SignalRate RecordedSignal CatalogEntry
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class TripDiagnostics {
        +counts: dict[str, int]
        +misses: dict[str, int]
    }
    class LoggedEvent {
        +t: float
        +kind: str
        +detail: str | None
    }
    class SignalRate {
        +name: str
        +samples: int
        +rate: float | None
    }
    class RecordedSignal {
        +name: str
        +label: str
        +unit: str
        +source: str
    }
    class CatalogEntry {
        +name: str
        +label: str
        +unit: str
        +source: str
        +status: str
        +to_json() dict[str, object]
    }
    TripDiagnostics --> "*" LoggedEvent : +events
    TripDiagnostics --> "*" SignalRate : +rates
```
