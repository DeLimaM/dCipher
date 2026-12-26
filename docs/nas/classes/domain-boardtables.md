# Package `domain/boardtables`

Tables drawn from the definitions for the board: [what it does with them](../board-tables.md).

```mermaid
%% uml packages TB: domain/boardtables
flowchart TB
    domain_analysis["«package»<br/><b>domain::analysis</b>"]
    domain_boardtables["«package»<br/><b>domain::boardtables</b>"]
    domain_signals["«package»<br/><b>domain::signals</b>"]
    domain_boardtables -. «import» .-> domain_analysis
    domain_boardtables -. «import» .-> domain_signals
```

## What to ask the car

```mermaid
%% uml classes LR: PollPlan PollRequest PollPlanError | EngineGate BoardTable
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class PollPlan {
        +version: str
        +defs_sha256: str
        +tx_id: int
        +rx_id: int
        +padding: int | None
        +min_interval_ms: int
        +timeout_ms: int
        +of(defs: Definitions) Self$
        +etag: str
        +to_json() dict[str, object]
        +to_text() str
    }
    class PollRequest {
        +name: str
        +service: int
        +ident: int
        +period_ms: int
        +of(signal, min_interval_ms) Self$
        +to_json() dict[str, object]
        +to_text() str
    }
    class PollPlanError
    class EngineGate["domain::signals::EngineGate"]
    class BoardTable["web::reception::BoardTable"] {
        <<interface>>
    }
    PollPlan --> "*" PollRequest : +requests
    PollPlan ..> PollPlanError : «create»
    PollPlan --> "1" EngineGate : +engine
    BoardTable <|.. PollPlan
    PollRequest ..> PollPlanError : «create»
```

## How to decode the MediaNav dashboard

```mermaid
%% uml classes TB: domain/boardtables/live_table.py LiveTable Output Source LiveTableError SignalDependencies | Definitions BoardTable
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class domain_boardtables_live_table["boardtables::live_table"] {
        <<module>>
        +dashboard_table(defs) LiveTable
        +dashboard_outputs(defs) list[Output]
    }
    class LiveTable {
        +version: str
        +entries: tuple[Entry, ...]
        +of(defs, outputs, flow) Self$
        +etag: str
        +to_json() dict[str, object]
        +to_text() str
    }
    class Output {
        +key: str
        +digits: int
        +cap: float | None
        +check()
        +to_json(positions) dict[str, object]
        +to_text(positions: Mapping[str, int]) str
        +written(value: float) str | None
    }
    class Source {
        +signal: str
        +factor: float
        +offset: float
        +valid: tuple[float, ...]
        +skip: tuple[float, ...]
        +keeps(raw: float) bool
        +to_json(positions) dict[str, object]
        +to_text(positions: Mapping[str, int]) str
    }
    class LiveTableError
    class SignalDependencies {
        +of(signals: Sequence[str]) set[str]
    }
    class Definitions["domain::signals::Definitions"]
    class BoardTable["web::reception::BoardTable"] {
        <<interface>>
    }
    domain_boardtables_live_table ..> LiveTable : «use»
    domain_boardtables_live_table ..> Output : «create»
    domain_boardtables_live_table ..> Source : «create»
    domain_boardtables_live_table ..> LiveTableError : «create»
    domain_boardtables_live_table ..> SignalDependencies : «create»
    LiveTable --> "*" Output : +outputs
    LiveTable ..> LiveTableError : «create»
    LiveTable ..> SignalDependencies : «create»
    BoardTable <|.. LiveTable
    Output --> "*" Source : +sources
    Output ..> LiveTableError : «create»
    SignalDependencies ..> LiveTableError : «create»
    domain_boardtables_live_table ..> Definitions : «use»
```

## Entries of the decoding table: values

```mermaid
%% uml classes TB: PolledEntry BroadcastEntry DerivedEntry RpnFormula domain/boardtables/rpn.py | LiveTable
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class PolledEntry {
        +signal: Signal
        +name: str
        +to_json() dict[str, object]
        +to_text() str
    }
    class BroadcastEntry {
        +signal: Broadcast
        +name: str
        +to_json() dict[str, object]
        +to_text() str
    }
    class DerivedEntry {
        +name: str
        +triggers: tuple[int, ...]
        +to_json() dict[str, object]
        +to_text() str
    }
    class RpnFormula {
        +tokens: list[str]
        +constants: int
    }
    class domain_boardtables_rpn["boardtables::rpn"] {
        <<module>>
        +number_text(value: object) str
    }
    class LiveTable
    PolledEntry --> "1" RpnFormula : +formula
    BroadcastEntry --> "1" RpnFormula : +formula
    DerivedEntry --> "1" RpnFormula : +formula
    RpnFormula ..> domain_boardtables_rpn : «use»
```

## Entries of the decoding table: flow

```mermaid
%% uml classes TB: RateEntry PerDistanceEntry Flow | LiveTable domain/boardtables/rpn.py
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class RateEntry {
        +counter: int
        +name: str
        +to_json() dict[str, object]
        +to_text() str
    }
    class PerDistanceEntry {
        +rate: int
        +speed: int
        +name: str
        +to_json() dict[str, object]
        +to_text() str
    }
    class Flow {
        +rate: str
        +per: str
        +counter: str
        +speed: str
        +modulo: int
        +max_step: int
        +window: float
        +min_span: float
        +emit_every: float
        +gap: float
        +restart: float
        +factor: float
        +scale: float
        +min_speed: float
        +check(defs: Definitions)
    }
    class LiveTable
    class domain_boardtables_rpn["boardtables::rpn"] {
        <<module>>
    }
    RateEntry --> "1" Flow : +flow
    RateEntry ..> domain_boardtables_rpn : «use»
    PerDistanceEntry --> "1" Flow : +flow
    PerDistanceEntry ..> domain_boardtables_rpn : «use»
    LiveTable ..> Flow : «use»
```

## The same decoding done by the NAS, to check the board

```mermaid
%% uml classes LR: LiveReference LiveFlow | Flow Decoder PassiveIsoTp
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class LiveReference {
        +kept: dict[tuple[int, int], float]
        +frame(ts, can_id, data) list[tuple[str, float]]
        +shown() list[tuple[str, str]]
    }
    class LiveFlow {
        +feed(ts, samples) list[tuple[str, float]]
    }
    class Flow
    class Decoder["domain::signals::Decoder"]
    class PassiveIsoTp["domain::signals::PassiveIsoTp"]
    LiveReference ..> LiveFlow : «create»
    LiveReference *--> "1" Decoder : +decoder
    LiveReference *--> "1" PassiveIsoTp : +isotp
    LiveFlow --> "1" Flow : +flow
```
