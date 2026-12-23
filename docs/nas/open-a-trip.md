# Opening a trip in the dashboard

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    actor Browser
    participant C as :TripRoutes
    participant L as :SqliteTripRepository
    participant A as :TripAnswers
    participant M as :ResponseCache
    participant S as :AnswerStore
    participant R as :TripRenderer

    Browser->>C: GET /api/session/id/data
    C->>L: all()
    L-->>C: TripList
    C->>A: of_trip(trip, kind)
    A->>M: fetch(key, compute)
    opt not in memory
        Note over A,M: calls compute, given by the first
        A->>S: read(entry)
        S-->>A: RenderedAnswer, or None
        opt not prepared
            A->>R: of_trip(trip, kind)
            R-->>A: RenderedAnswer
        end
        A-->>M: Response
    end
    M-->>A: Response
    A-->>C: Response
    C-->>Browser: 200, gzip, ETag
```

| Route | `TripPages` | `presenters.py` |
|---|---|---|
| `…/data` | `data` | `present_data` |
| `…/events` | `events` | `present_events` |
| `…/stats` | `stats` | `present_stats` |
| `…/stats?from=&to=` | `stats`, never prepared | `present_stats` |
| `/api/overall` | `all_trips` | `present_all_trips` |

A key in memory holds the question, the version of the trip file and the statuses of the signals: a trip decoded again,
or a badge lifted, never gets an old answer.

## Computing an answer

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    participant R as :TripRenderer
    participant A as :TripPages
    participant T as :SqliteTripRepository
    participant M as :SeriesCache
    participant D as :TripDatabase
    participant S as :SeriesStore
    participant P as web/dashboard/presenters.py

    R->>A: data(trip)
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
    R->>P: present_data(data)
    P-->>R: dict
```

## Preparing the answers ahead

The NAS dashboard only reads the folder: the reception service computes for it, every minute.

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    participant T as :PreparingThread
    participant P as application/answers.py
    participant D as :SqliteTripRepository
    participant S as :AnswerStore
    participant R as :TripRenderer
    participant U as :TripPages

    T->>P: prepare_answers(trips, pages, renderer, cache)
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
        P->>U: totals(trip)
        P->>D: release_series()
    end
    P->>S: keep_only(subjects)
    P->>R: of_all(trips)
```

Code: [`web/dashboard`](classes/web-dashboard.md), [`application/answers`](classes/application-answers.md),
[`infrastructure/sessions`](classes/infrastructure-sessions.md),
[`infrastructure/tripcache`](classes/infrastructure-tripcache.md). Figures: [`performance.md`](../performance.md).
