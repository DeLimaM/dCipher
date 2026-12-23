# Package `infrastructure/definitions`

Reads and checks `definitions.yaml`.

```mermaid
%% uml packages TB: infrastructure/definitions
flowchart TB
    domain_signals["«package»<br/><b>domain::signals</b>"]
    infrastructure_definitions["«package»<br/><b>infrastructure::definitions</b>"]
    infrastructure_definitions -. «import» .-> domain_signals
```

## Contents

```mermaid
%% uml classes LR: infrastructure/definitions | Definitions Signal Broadcast Derived EngineGate Formula
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class DefinitionError
    class EntryFields {
        +integer(key: str, low: int, high: int) int
        +positive(key: str, default: float) float
        +not_negative(key: str) float
        +flag(key: str) bool
        +text(key: str, default: str) str
        +formula() Formula
        +byte_formula(nbytes: int) Formula
    }
    class infrastructure_definitions["definitions"] {
        <<module>>
        +parse_definitions(text: str) Definitions
        +read_definitions(path: Path) Definitions
    }
    class Definitions["domain::signals::Definitions"]
    class Signal["domain::signals::Signal"]
    class Broadcast["domain::signals::Broadcast"]
    class Derived["domain::signals::Derived"]
    class EngineGate["domain::signals::EngineGate"]
    class Formula["domain::signals::Formula"]
    EntryFields ..> DefinitionError : «create»
    EntryFields ..> Formula : «create»
    infrastructure_definitions ..> DefinitionError : «create»
    infrastructure_definitions ..> EntryFields : «create»
    infrastructure_definitions ..> Definitions : «create»
    infrastructure_definitions ..> Signal : «create»
    infrastructure_definitions ..> Broadcast : «create»
    infrastructure_definitions ..> Derived : «create»
    infrastructure_definitions ..> EngineGate : «create»
```
