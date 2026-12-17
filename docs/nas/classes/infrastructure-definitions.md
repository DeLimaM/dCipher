# Package `infrastructure/definitions`

Reads and checks `definitions.yaml`.

```mermaid
%% uml packages TB: infrastructure/definitions
flowchart TB
    domain_signals["«package»<br/><b>domain::signals</b>"]
    infrastructure_definitions["«package»<br/><b>infrastructure::definitions</b>"]
    infrastructure_definitions -. «import» .-> domain_signals
```

## Classes

```mermaid
%% uml classes LR: infrastructure/definitions | Definitions Signal Broadcast Derived EngineGate Formula
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class DefinitionError
    class DefinitionsFile {
        +read() Definitions
    }
    class DefinitionsParser {
        +parse(text: str) Definitions
    }
    class EntryFields {
        +integer(key: str, low: int, high: int) int
        +positive(key: str, default: float) float
        +not_negative(key: str) float
        +flag(key: str) bool
        +text(key: str, default: str) str
        +formula() Formula
        +byte_formula(nbytes: int) Formula
    }
    class Definitions["domain::signals::Definitions"]
    class Signal["domain::signals::Signal"]
    class Broadcast["domain::signals::Broadcast"]
    class Derived["domain::signals::Derived"]
    class EngineGate["domain::signals::EngineGate"]
    class Formula["domain::signals::Formula"]
    DefinitionsFile ..> DefinitionsParser : «create»
    DefinitionsParser ..> DefinitionError : «create»
    DefinitionsParser ..> EntryFields : «create»
    DefinitionsParser ..> Definitions : «create»
    DefinitionsParser ..> Signal : «create»
    DefinitionsParser ..> Broadcast : «create»
    DefinitionsParser ..> Derived : «create»
    DefinitionsParser ..> EngineGate : «create»
    EntryFields ..> DefinitionError : «create»
    EntryFields ..> Formula : «create»
```
