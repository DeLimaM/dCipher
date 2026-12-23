# Package `domain/trips`

A trip: what the board recorded (`domain/recording`), where it is cut (`domain/cutting`), how it is described
(`domain/trips`). None of the three imports another package.

## Recording and cutting

```mermaid
%% uml classes TB: domain/recording domain/cutting | domain/dating.py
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
    class Trip {
        +mode: str
        +boot_id: int
        +session: int
        +start_uptime_ms: int
        +firmware: str
        +truncated: bool
        +duration_s: float
        +clock_reading: ClockReading | None
        +anchored_start: float | None
    }
    class Cut["domain::cutting::Cut"] {
        +started: bool
        +ts: float
    }
    class TripCutter["domain::cutting::TripCutter"] {
        +in_trip: bool
        +last_engine: float
        +last_ts: float
        +stop() Cut | None
        +feed(ts, can_id, data) list[Cut]
    }
    class domain_dating["dating"] {
        <<module>>
    }
    TripFrame ..> ClockReading : «create»
    Trip --> "*" TripFrame : +frames
    Trip --> "*" TripEvent : +events
    TripCutter ..> Cut : «create»
    domain_dating ..> Trip : «use»
```

## The list of trips

```mermaid
%% uml classes LR: TripList TripDescription Silence TripSummary domain/trips.py | TripDescriber
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class TripList {
        +of_versions(versions) TripList$
        +find(session_id) TripDescription | None
        +complete() TripList
        +finished() TripList
    }
    class TripDescription {
        +id: str
        +file: str
        +redecoded: bool
        +started: str
        +ended: str | None
        +iface: str | None
        +mode: str | None
        +vin: str | None
        +defs_version: str
        +samples: int
        +events: int
        +t0: float | None
        +t1: float | None
        +duration_s: float
        +incomplete: bool
        +distance_km: float
        +top_speed: float | None
        +l100: float | None
        +eco: str | None
        +coolant_start: float | None
        +kind: str
        +seen: list[str]
        +stamp: str
        +raw_path: str | None
        +stale_defs: bool
        +start: float
        +end: float
        +version: tuple[str, str]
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
    class TripDescriber["infrastructure::sessions::TripDescriber"]
    TripList ..> TripDescription : «use»
    TripDescription --> "*" Silence : +silenced
    TripDescriber --> "*" TripDescription : -described
    TripDescriber ..> domain_trips : «use»
```

## What a recording holds

```mermaid
%% uml classes LR: TripDiagnostics LoggedEvent SignalRate RecordedSignal CatalogEntry | TripPages TripDatabase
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
        +label: str | None
        +unit: str | None
        +source: str | None
    }
    class CatalogEntry {
        +name: str
        +label: str
        +unit: str
        +source: str
        +status: str
        +to_json() dict[str, object]
    }
    class TripPages["application::answers::TripPages"]
    class TripDatabase["infrastructure::sessions::TripDatabase"]
    TripDiagnostics --> "*" LoggedEvent : +events
    TripDiagnostics --> "*" SignalRate : +rates
    TripPages ..> CatalogEntry : «create»
    TripDatabase ..> LoggedEvent : «create»
    TripDatabase ..> SignalRate : «create»
    TripDatabase ..> RecordedSignal : «create»
```
