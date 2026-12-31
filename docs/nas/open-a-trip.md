# Opening a trip in the dashboard

The reception has already written every answer in the file of the trip: the dashboard sends it as it is.

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    actor Browser
    participant C as :TripRoutes
    participant F as :TripFolder
    participant A as :TripAnswers
    participant M as :ResponseCache
    participant W as web/dashboard/answers.py

    Browser->>C: GET /api/session/id/data
    C->>F: all()
    F-->>C: TripList
    C->>A: of_trip(trip, kind)
    A->>M: fetch(key, compute)
    opt not in memory
        Note over A,M: calls compute, given by the first
        A->>F: answer(trip, kind)
        F-->>A: RenderedAnswer, or None
        opt file made by another version
            A->>F: content(trip_id)
            F-->>A: DecodedTrip
            A->>W: render_trip(trip, decoded, defs)
            W-->>A: RenderedAnswer
        end
        A-->>M: Response
    end
    M-->>A: Response
    A-->>C: Response
    C-->>Browser: 200, gzip, ETag
```

| Route | Result of `application/answers.py` | `presenters.py` |
|---|---|---|
| `…/data` | `TripData` | `present_data` |
| `…/events` | `TripEvents` | `present_events` |
| `…/stats` | `TripStats` | `present_stats` |
| `…/stats?from=&to=` | `TripStats` of a part, computed on demand | `present_stats` |
| `/api/overall` | `AllTrips` | `present_all_trips` |

A key in memory holds the question and the revision of the trip, a hash of what was decoded: a trip that changed never
gets an old answer, one made again the same keeps it.

## After a change of code or definitions

```mermaid
stateDiagram-v2
    direction LR
    state "File up to date" as Current
    state "File of another version" as Old
    [*] --> Current: trip made
    Current --> Old: deployment
    Old --> Current: made again, newest first
```

`BackgroundTrips` makes the files again one by one, when nothing is arriving. Until then the trip stays in the list and
its pages are computed from the values its file holds.

Code: [`web/dashboard`](classes/web-dashboard.md), [`application/answers`](classes/application-answers.md),
[`infrastructure/library`](classes/infrastructure-library.md). Figures: [`performance.md`](../performance.md).
