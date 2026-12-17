# Package `domain/trip`

A trip: what the board recorded, where it is cut, how it is described.

```mermaid
%% uml packages TB: domain/trip
flowchart TB
    domain_trip["«package»<br/><b>domain::trip</b>"]
```

It imports no other package.

## Recording and cutting

```mermaid
%% uml classes TB: Trip TripFrame TripEvent ClockReading TripCutter Cut TripTime | AnchorDating
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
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
    class ClockReading {
        +ms: int
        +minutes: int
    }
    class TripCutter {
        +in_trip: bool
        +last_engine: float
        +last_ts: float
        +stop() Cut | None
        +feed(ts, can_id, data) list[Cut]
    }
    class Cut {
        +started: bool
        +ts: float
    }
    class TripTime {
        +start: float
        +approximate: bool
        +source: str
    }
    class AnchorDating["domain::dating::AnchorDating"]
    Trip --> "*" TripFrame : +frames
    Trip --> "*" TripEvent : +events
    TripFrame ..> ClockReading : «create»
    TripCutter ..> Cut : «create»
    AnchorDating ..> TripTime : «create»
```

## The list of trips

```mermaid
%% uml classes LR: TripList TripDescription Silence TripSummary | SummaryReader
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
        +kind_of(distance_km, samples) str$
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
    class SummaryReader["infrastructure::sessions::SummaryReader"]
    TripList ..> TripDescription : «use»
    TripDescription --> "*" Silence : +silenced
    SummaryReader ..> TripSummary : «create»
```

## What a recording holds

```mermaid
%% uml classes LR: TripDiagnostics LoggedEvent SignalRate RecordedSignal CatalogEntry | SignalCatalog TripDatabase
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
    class SignalCatalog["application::trips::SignalCatalog"]
    class TripDatabase["infrastructure::sessions::TripDatabase"]
    TripDiagnostics --> "*" LoggedEvent : +events
    TripDiagnostics --> "*" SignalRate : +rates
    SignalCatalog ..> CatalogEntry : «create»
    TripDatabase ..> LoggedEvent : «create»
    TripDatabase ..> SignalRate : «create»
    TripDatabase ..> RecordedSignal : «create»
```
