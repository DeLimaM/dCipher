# Opening a trip in the dashboard

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    actor Browser
    participant C as :TripController
    participant L as :ListTrips
    participant V as :VersionedResponses
    participant M as :ResponseCache
    participant A as :TripAnswers
    participant S as :AnswerStore
    participant R as :TripRenderer

    Browser->>C: GET /api/session/id/data
    C->>L: execute()
    L-->>C: TripList
    C->>V: fetch(trips, question, compute)
    V->>M: fetch(key, compute)
    opt not in memory
        M->>A: of_trip(trip, kind)
        A->>S: read(entry)
        S-->>A: RenderedAnswer, or None
        opt not prepared
            A->>R: respond(trip, kind)
            R-->>A: Response
        end
        A-->>M: Response
    end
    M-->>V: Response
    V-->>C: Response
    C-->>Browser: 200, gzip, ETag
```

| Route | Action | Presenter |
|---|---|---|
| `…/data` | `ShowTripData` | `TripDataPresenter` |
| `…/events` | `ShowTripEvents` | `TripEventsPresenter` |
| `…/stats` | `ShowTripStats` | `TripStatsPresenter` |
| `…/stats?from=&to=` | `ShowTripStats`, never prepared | `TripStatsPresenter` |
| `/api/overall` | `ShowAllTrips` | `AllTripsPresenter` |

A key in memory holds the question, the version of the trip file and the statuses of the signals: a trip decoded again,
or a badge lifted, never gets an old answer.

## Computing an answer

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    participant R as :TripRenderer
    participant A as :ShowTripData
    participant T as :SqliteTripRepository
    participant M as :SeriesCache
    participant D as :TripDatabase
    participant S as :SeriesStore
    participant P as :TripDataPresenter

    R->>A: execute(trip)
    A->>T: series(trip)
    T->>M: get(version)
    opt not among the last trips opened
        T->>D: signals()
        T->>S: find(trip)
        opt not stored apart
            T->>D: samples()
        end
        T->>M: put(version, series)
    end
    T-->>A: TripSeries
    A-->>R: TripData
    R->>P: present(data)
    P-->>R: dict
```

## Preparing the answers ahead

The NAS dashboard only reads the folder: the reception service computes for it, every minute.

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    participant T as :PreparingThread
    participant P as :PrepareAnswers
    participant D as :SqliteTripRepository
    participant S as :AnswerStore
    participant R as :TripRenderer
    participant U as :SumUpTrip

    T->>P: execute()
    P->>D: all()
    D-->>P: TripList
    loop each complete trip, newest first
        loop data, stats, events
            P->>S: has(entry)
            opt missing
                P->>R: of_trip(trip, kind)
                R-->>P: RenderedAnswer
                P->>S: save(entry, answer)
            end
        end
        opt long trip
            P->>D: store_series(trip)
        end
        P->>U: execute(trip)
        P->>D: release_series()
    end
    P->>S: keep_only(subjects)
    P->>R: of_all(trips)
```

Classes: [`web/dashboard`](classes/web-dashboard.md), [`application/trips`](classes/application-trips.md),
[`infrastructure/sessions`](classes/infrastructure-sessions.md),
[`infrastructure/tripcache`](classes/infrastructure-tripcache.md). Figures: [`performance.md`](../performance.md).
