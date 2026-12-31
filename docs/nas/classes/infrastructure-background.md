# Package `infrastructure/background`

The thread of the reception service that makes the trips.

```mermaid
%% uml packages TB: infrastructure/background
flowchart TB
    application_trips["«package»<br/><b>application::trips</b>"]
    infrastructure_background["«package»<br/><b>infrastructure::background</b>"]
    infrastructure_background -. «import» .-> application_trips
```

## Contents

```mermaid
%% uml classes LR: BackgroundTrips | ArchiveToTrips TripLibrary TripMaker TripWorkshop
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class BackgroundTrips {
        -make_overview: Callable[[], None]
        -clock: Callable[[], float]
        +start()
        +expect(card: str)
        +upload_over()
        +stop()
        +work() bool
    }
    class ArchiveToTrips["application::trips::ArchiveToTrips"]
    class TripLibrary["application::trips::TripLibrary"] {
        <<interface>>
    }
    class TripMaker["application::trips::TripMaker"]
    class TripWorkshop["application::reception::TripWorkshop"] {
        <<interface>>
    }
    BackgroundTrips --> "1" ArchiveToTrips : -archive
    BackgroundTrips --> "1" TripLibrary : -library
    BackgroundTrips --> "1" TripMaker : -maker
    TripWorkshop <|.. BackgroundTrips
```
