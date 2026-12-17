# Package `web/dashboard`

Routes of `dcipher dash`: [`protocols.md`](../../protocols.md#15-dashboard-api).

```mermaid
%% uml packages TB: web/dashboard
flowchart TB
    application_ports["«package»<br/><b>application::ports</b>"]
    application_trips["«package»<br/><b>application::trips</b>"]
    domain_analysis["«package»<br/><b>domain::analysis</b>"]
    domain_signals["«package»<br/><b>domain::signals</b>"]
    domain_trip["«package»<br/><b>domain::trip</b>"]
    web_dashboard["«package»<br/><b>web::dashboard</b>"]
    web_http["«package»<br/><b>web::http</b>"]
    web_dashboard -. «import» .-> application_ports
    web_dashboard -. «import» .-> application_trips
    web_dashboard -. «import» .-> domain_analysis
    web_dashboard -. «import» .-> domain_signals
    web_dashboard -. «import» .-> domain_trip
    web_dashboard -. «import» .-> web_http
```

## Controllers

```mermaid
%% uml classes TB: TripController AllTripsController TripsController | ListTrips VersionedResponses TripAnswers
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class TripController {
        +get(request: Request) Response
    }
    class AllTripsController {
        +get(_: Request) Response
    }
    class TripsController {
        +get(request: Request) Response
    }
    class ListTrips["application::trips::ListTrips"]
    class VersionedResponses
    class TripAnswers
    TripController --> "1" ListTrips : -list_trips
    TripController --> "1" VersionedResponses : -responses
    TripController --> "1" TripAnswers : -answers
    AllTripsController --> "1" ListTrips : -list_trips
    AllTripsController --> "1" VersionedResponses : -responses
    AllTripsController --> "1" TripAnswers : -answers
    TripsController --> "1" ListTrips : -list_trips
```

## Answers computed once

```mermaid
%% uml classes LR: VersionedResponses TripAnswers | ResponseCache SignalStatuses AnswerCache TripRenderer
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class VersionedResponses {
        +fetch(trips, question, compute) Response
    }
    class TripAnswers {
        +of_trip(trip, kind) Response
        +of_window(trip, start, end) Response
        +of_all(trips: TripList) Response
    }
    class ResponseCache["web::http::ResponseCache"]
    class SignalStatuses["application::trips::SignalStatuses"]
    class AnswerCache["application::ports::AnswerCache"] {
        <<interface>>
    }
    class TripRenderer
    VersionedResponses --> "1" ResponseCache : -responses
    VersionedResponses --> "1" SignalStatuses : -statuses
    TripAnswers --> "1" SignalStatuses : -statuses
    TripAnswers --> "1" AnswerCache : -cache
    TripAnswers --> "1" TripRenderer : -renderer
```

## From an action to its answer

```mermaid
%% uml classes TB: TripRenderer | ShowTripData ShowTripStats ShowTripEvents ShowAllTrips
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class TripRenderer {
        +of_trip(trip, kind) RenderedAnswer
        +of_all(trips: TripList) RenderedAnswer
        +respond(trip, kind) Response
        +respond_window(trip, start, end) Response
        +respond_all(trips: TripList) Response
        +compressed(response) RenderedAnswer$
    }
    class ShowTripData["application::trips::ShowTripData"]
    class ShowTripStats["application::trips::ShowTripStats"]
    class ShowTripEvents["application::trips::ShowTripEvents"]
    class ShowAllTrips["application::trips::ShowAllTrips"]
    TripRenderer --> "1" ShowTripData : -data
    TripRenderer --> "1" ShowTripStats : -stats
    TripRenderer --> "1" ShowTripEvents : -events
    TripRenderer --> "1" ShowAllTrips : -overall
```

## Presenters: from a result to its JSON

```mermaid
%% uml classes LR: TripDataPresenter TripEventsPresenter TripStatsPresenter AllTripsPresenter BandsPresenter HeatMapPresenter | TripRenderer
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class TripDataPresenter {
        +present(data: TripData) dict[str, object]
    }
    class TripEventsPresenter {
        +present(events) dict[str, object]
    }
    class TripStatsPresenter {
        +present(stats: TripStats) dict[str, object]
    }
    class AllTripsPresenter {
        +present(overview) dict[str, object]
    }
    class BandsPresenter {
        +present(counts) dict[str, object]
    }
    class HeatMapPresenter {
        +present(heat_map) dict[str, object] | None
    }
    class TripRenderer
    TripStatsPresenter ..> BandsPresenter : «create»
    TripStatsPresenter ..> HeatMapPresenter : «create»
    AllTripsPresenter ..> BandsPresenter : «create»
    AllTripsPresenter ..> HeatMapPresenter : «create»
    TripRenderer ..> TripDataPresenter : «create»
    TripRenderer ..> TripEventsPresenter : «create»
    TripRenderer ..> TripStatsPresenter : «create»
    TripRenderer ..> AllTripsPresenter : «create»
```

## Files of the interface

```mermaid
%% uml classes LR: StaticController InterfaceFiles | FolderFiles ResponseCache
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class StaticController {
        +routes() list[Route]
        +get(request: Request) Response
    }
    class InterfaceFiles {
        <<interface>>
        +version(name: str) tuple[int, int]
        +read(name: str) bytes
    }
    class FolderFiles["infrastructure::files::FolderFiles"]
    class ResponseCache["web::http::ResponseCache"]
    StaticController --> "1" InterfaceFiles : -files
    StaticController --> "1" ResponseCache : -responses
    InterfaceFiles <|.. FolderFiles
```
