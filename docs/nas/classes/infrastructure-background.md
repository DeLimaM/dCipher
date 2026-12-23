# Package `infrastructure/background`

Threads of the reception service.

```mermaid
%% uml packages TB: infrastructure/background
flowchart TB
    application_reception["«package»<br/><b>application::reception</b>"]
    domain_dating["«package»<br/><b>domain::dating</b>"]
    infrastructure_background["«package»<br/><b>infrastructure::background</b>"]
    infrastructure_background -. «import» .-> application_reception
    infrastructure_background -. «import» .-> domain_dating
```

## Contents

```mermaid
%% uml classes LR: CuttingThread PreparingThread | CuttingQueue CutArchive
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class CuttingThread {
        -log: Callable[[str], None]
        +cut(card, written, arrival)
        +settle(now: float)
        +join()
        +stop()
    }
    class PreparingThread {
        -prepare: Callable[[], object]
        -log: Callable[[str], None]
        +start()
        +stop()
        +join()
    }
    class CuttingQueue["application::reception::CuttingQueue"] {
        <<interface>>
    }
    class CutArchive["application::reception::CutArchive"]
    CuttingQueue <|.. CuttingThread
    CuttingThread --> "1" CutArchive : -cutting
```
