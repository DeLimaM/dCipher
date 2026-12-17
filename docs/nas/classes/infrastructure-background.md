# Package `infrastructure/background`

Threads of the reception service.

```mermaid
%% uml packages TB: infrastructure/background
flowchart TB
    application_ports["«package»<br/><b>application::ports</b>"]
    application_reception["«package»<br/><b>application::reception</b>"]
    application_trips["«package»<br/><b>application::trips</b>"]
    domain_dating["«package»<br/><b>domain::dating</b>"]
    infrastructure_background["«package»<br/><b>infrastructure::background</b>"]
    infrastructure_background -. «import» .-> application_ports
    infrastructure_background -. «import» .-> application_reception
    infrastructure_background -. «import» .-> application_trips
    infrastructure_background -. «import» .-> domain_dating
```

## Cutting the archive

```mermaid
%% uml classes LR: CuttingThread | CuttingQueue CutArchive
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
    class CuttingQueue["application::ports::CuttingQueue"] {
        <<interface>>
    }
    class CutArchive["application::reception::CutArchive"]
    CuttingQueue <|.. CuttingThread
    CuttingThread --> "1" CutArchive : -cutting
```

## Preparing the answers

```mermaid
%% uml classes LR: PreparingThread | PrepareAnswers
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class PreparingThread {
        -log: Callable[[str], None]
        +start()
        +stop()
        +join()
    }
    class PrepareAnswers["application::trips::PrepareAnswers"]
    PreparingThread --> "1" PrepareAnswers : -prepare
```
