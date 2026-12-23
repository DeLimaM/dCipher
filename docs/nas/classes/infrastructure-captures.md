# Package `infrastructure/captures`

Captures of a card, cut into trips as they arrive.

```mermaid
%% uml packages LR: infrastructure/captures
flowchart LR
    application_reception["«package»<br/><b>application::reception</b>"]
    domain_cutting["«package»<br/><b>domain::cutting</b>"]
    domain_dating["«package»<br/><b>domain::dating</b>"]
    domain_recording["«package»<br/><b>domain::recording</b>"]
    domain_signals["«package»<br/><b>domain::signals</b>"]
    infrastructure_captures["«package»<br/><b>infrastructure::captures</b>"]
    infrastructure_sessions["«package»<br/><b>infrastructure::sessions</b>"]
    infrastructure_tripformat["«package»<br/><b>infrastructure::tripformat</b>"]
    infrastructure_captures -. «import» .-> application_reception
    infrastructure_captures -. «import» .-> domain_cutting
    infrastructure_captures -. «import» .-> domain_dating
    infrastructure_captures -. «import» .-> domain_recording
    infrastructure_captures -. «import» .-> domain_signals
    infrastructure_captures -. «import» .-> infrastructure_sessions
    infrastructure_captures -. «import» .-> infrastructure_tripformat
```

## Receiving the pieces

```mermaid
%% uml classes LR: CaptureStore SettledTrip | TripAssembler CaptureFolder domain/dating.py
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class CaptureStore {
        -date: Callable[[Trip, Arrival], TripTime]
        +resume()
        +received(piece, arrival)
        +settle(now: float)
        +close()
        +session_ids() set[str]
    }
    class SettledTrip {
        +trip: OpenTrip
        +capture: str
        +last_engine: float
        +last_ts: float
    }
    class TripAssembler
    class CaptureFolder
    class domain_dating["dating"] {
        <<module>>
    }
    CaptureStore --> "0..1" SettledTrip : -settled
    CaptureStore --> "1" TripAssembler : -trips
    CaptureStore --> "1" CaptureFolder : -folder
    CaptureStore ..> domain_dating : «use»
    TripAssembler ..> SettledTrip : «create»
```

## The open trip

```mermaid
%% uml classes TB: TripAssembler CurrentCapture OpenTrip LiveSession | TripCutter TripRebuilder
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class TripAssembler {
        -name: Callable[[float], str]
        -publish: Callable[[str, Path, bool, TripTime], None]
        +last_ts: float
        +state() TripState | None
        +restore(state: TripState)
        +reopen(settled: SettledTrip, known: int)
        +follow(name: str, meta: CaptureMeta)
        +extend(name: str, approximate: bool)
        +feed(data: bytes)
        +stop()
        +settle() SettledTrip
        +abandon()
    }
    class CurrentCapture {
        +name: str
        +meta: CaptureMeta
        +feed(data) Iterator[tuple[float, TripFrame | TripEvent]]
        +first_frame_in(data: bytes) float | None
    }
    class OpenTrip {
        +session_id: str
        +t0: float
        +source: str
        +approximate: bool
        +captures: list[str]
        +done: bool
    }
    class LiveSession {
        +write(record, ts)
        +commit()
        +close()
        +abandon()
    }
    class TripCutter["domain::cutting::TripCutter"]
    class TripRebuilder
    TripAssembler --> "0..1" CurrentCapture : +capture
    TripAssembler --> "0..1" OpenTrip : +trip
    TripAssembler ..> LiveSession : «create»
    TripAssembler *--> "1" TripCutter : -cutter
    TripAssembler ..> TripRebuilder : «create»
    OpenTrip --> "0..1" LiveSession : +live
```

## Its files

```mermaid
%% uml classes TB: CaptureFolder CaptureMeta TripState TripManifest Capture TripRebuilder | TripReader TripWriter
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class CaptureFolder {
        +path(capture: str) Path
        +blocks(capture: str) Iterator[bytes]
        +after(capture: str) list[str]
        +written_at(capture: str) float
        +meta(capture: str) CaptureMeta | None
        +known_meta(capture: str) CaptureMeta
        +add(capture: str, meta: CaptureMeta)
        +latest() str
        +sources(captures: list[str]) list[Capture]
        +has_manifest(capture: str, t0: float) bool
        +manifest(capture, t0) TripManifest
        +save_manifest(capture, t0, manifest)
    }
    class CaptureMeta {
        +boot: int
        +start: float
        +source: str
        +approximate: bool
        +mode: str
        +firmware: str
        +of_json(text: str) CaptureMeta | None$
        +to_json() str
    }
    class TripState {
        +t0: float
        +source: str
        +approximate: bool
        +session: str
        +captures: list[str]
        +last_engine: float
        +last_ts: float
    }
    class TripManifest {
        +session: str
        +done: bool
    }
    class Capture {
        +path: Path
        +start: float
        +source: str
    }
    class TripRebuilder {
        +write(out: BinaryIO) tuple[bool, TripTime]
    }
    class TripReader["infrastructure::tripformat::TripReader"]
    class TripWriter["infrastructure::tripformat::TripWriter"]
    CaptureFolder ..> CaptureMeta : «use»
    CaptureFolder ..> TripManifest : «create»
    CaptureFolder ..> Capture : «create»
    CaptureMeta --> "0..1" TripState : +prior
    TripRebuilder --> "*" Capture : -captures
    TripRebuilder ..> TripReader : «create»
    TripRebuilder ..> TripWriter : «create»
```

| Object | File, in `data/bus/<card>/` |
|---|---|
| `CaptureMeta` | `<capture>.json`: date of the capture, trip open when it started (`TripState`) |
| `TripManifest` | `trips/<capture>-<ms>.json`: session of the trip, so that a replay lands on the same one |
