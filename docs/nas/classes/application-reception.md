# Package `application/reception`

What the routes of the board need: the archive, and whoever makes the trips.

```mermaid
%% uml packages TB: application/reception
flowchart TB
    application_reception["«package»<br/><b>application::reception</b>"]
    domain_dating["«package»<br/><b>domain::dating</b>"]
    application_reception -. «import» .-> domain_dating
```

## Contents

```mermaid
%% uml classes LR: ArchiveRepository ArchiveResult ArchiveFormatError TripWorkshop | ArchiveStore BackgroundTrips
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class ArchiveRepository {
        <<interface>>
        +receive(card, first, body, arrival) ArchiveResult
    }
    class ArchiveResult {
        +next_seq: int
        +stored: int
        +duplicate: int
        +gaps: int
    }
    class ArchiveFormatError
    class TripWorkshop {
        <<interface>>
        +expect(card: str)
        +upload_over()
        +stop()
    }
    class ArchiveStore["infrastructure::archive::ArchiveStore"]
    class BackgroundTrips["infrastructure::background::BackgroundTrips"]
    ArchiveRepository <|.. ArchiveStore
    TripWorkshop <|.. BackgroundTrips
    ArchiveRepository ..> ArchiveResult : «use»
```
