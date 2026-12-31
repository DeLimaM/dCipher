# Package `domain/signals`

Signals of `definitions.yaml`, and decoding of the frames. It imports no other package.

## Definitions

```mermaid
%% uml classes TB: Definitions Signal Broadcast Derived EngineGate Formula FormulaError domain/signals/formula.py
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class Definitions {
        +version: str
        +sha256: str
        +tx_id: int
        +rx_id: int
        +padding: int | None
        +min_interval: float
        +timeout: float
        +polled: tuple[Signal, ...]
        +signal_for(service, ident) Signal | None
        +broadcast_for(can_id) tuple[Broadcast, ...]
        +statuses() dict[str, str]
        +all_entries() tuple[Signal | Derived | Broadcast, ...]
    }
    class Signal {
        +name: str
        +label: str
        +unit: str
        +service: int
        +ident: int
        +nbytes: int
        +period: float
        +status: str
        +poll: bool
        +request: bytes
    }
    class Broadcast {
        +name: str
        +label: str
        +unit: str
        +can_id: int
        +nbytes: int
        +status: str
        +min_period: float
    }
    class Derived {
        +name: str
        +label: str
        +unit: str
        +status: str
        +trigger: frozenset[str]
        +triggers: frozenset[str]
    }
    class EngineGate {
        +can_id: int
        +first_byte: int
        +nbytes: int
        +min_raw: int
    }
    class Formula {
        +text: str
        +names: frozenset[str]
    }
    class FormulaError
    class domain_signals_formula["signals::formula"] {
        <<module>>
        +byte_variables(data) dict[str, float]
    }
    Definitions --> "*" Signal : +signals
    Definitions --> "*" Signal : -by_key
    Definitions --> "*" Broadcast : +broadcast
    Definitions --> "*" Broadcast : -by_can_id
    Definitions --> "*" Derived : +derived
    Definitions --> "0..1" EngineGate : +engine
    Signal --> "1" Formula : +formula
    Broadcast --> "1" Formula : +formula
    Derived --> "1" Formula : +formula
    Formula ..> FormulaError : «create»
```

## Decoding

```mermaid
%% uml classes LR: Decoder Sample Event Identification PassiveIsoTp PartialMessage domain/signals/decoder.py domain/signals/identification.py | Definitions domain/decoding.py
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class Decoder {
        +latest: dict[str, float]
        +decode_broadcast(ts, can_id, data) tuple[list[Sample], list[Event]]
        +decode(ts, payload) tuple[list[Sample], list[Event]]
    }
    class Sample {
        +ts: float
        +signal: str
        +value: float
    }
    class Event {
        +ts: float
        +kind: str
        +detail: str
    }
    class Identification {
        +vin: str | None
        +calid: str | None
        +ecu_name: str | None
        +supported_pids: set[int] | None
        +uds: dict[int, str]
        +uds_refused: dict[int, int]
        +uds_silent: list[int]
        +uds_stopped: str | None
        +summary() str
        +report() str
    }
    class PassiveIsoTp {
        +feed(can_id: int, data: bytes) bytes | None
    }
    class PartialMessage {
        +total: int
        +next_sequence: int
        +content: bytearray
    }
    class domain_signals_decoder["signals::decoder"] {
        <<module>>
        +fault_code(high: int, low: int) str
        +supported_pids(base, mask) list[int]
    }
    class domain_signals_identification["signals::identification"] {
        <<module>>
        +readable(data: bytes) str
    }
    class Definitions
    class domain_decoding["decoding"] {
        <<module>>
    }
    Decoder ..> Sample : «create»
    Decoder ..> Event : «create»
    Decoder ..> domain_signals_decoder : «use»
    Decoder ..> domain_signals_identification : «use»
    Decoder --> "1" Definitions : +defs
    PassiveIsoTp --> "*" PartialMessage : -pending
    domain_signals_decoder ..> Event : «create»
    domain_signals_decoder ..> domain_signals_identification : «use»
    domain_decoding ..> Decoder : «create»
    domain_decoding ..> Sample : «use»
    domain_decoding ..> Event : «create»
    domain_decoding ..> PassiveIsoTp : «create»
```

## Read-only barrier

```mermaid
%% uml classes LR: domain/signals/whitelist.py LengthRule ForbiddenRequest | PollPlan PollRequest
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class domain_signals_whitelist["signals::whitelist"] {
        <<module>>
        +check_tx_id(can_id: int)
        +check_request(payload: bytes)
    }
    class LengthRule {
        +min_len: int
        +max_len: int
        +odd_only: bool
        +message: str
    }
    class ForbiddenRequest
    class PollPlan["domain::boardtables::PollPlan"]
    class PollRequest["domain::boardtables::PollRequest"]
    domain_signals_whitelist ..> ForbiddenRequest : «create»
    PollRequest ..> domain_signals_whitelist : «use»
    PollRequest ..> ForbiddenRequest : «use»
```

The only list of what may be asked to the car.
