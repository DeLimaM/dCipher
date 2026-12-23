# Dashboard API

Service `dash`, port 30130 on the NAS, 8765 on the laptop. Read-only: any method but `GET` gets 405.

```mermaid
sequenceDiagram
    actor B as Browser
    participant D as dash
    B->>D: GET /, scripts, styles
    B->>D: GET /api/sessions
    D-->>B: trips, catalogue of measurements
    B->>D: GET /api/session/id/data
    D-->>B: samples
    B->>D: GET /api/session/id/stats, events
```

| Route | Answer |
|---|---|
| `/api/health` | Alive, build |
| `/api/sessions` | Trips (`incomplete`: no end yet), signals and measurements |
| `/api/session/id/data` | Every sample |
| `/api/session/id/stats?from=&to=` | Figures, phases, distributions, engine map, accelerations |
| `/api/session/id/events` | Events, rates achieved |
| `/api/overall` | Every complete trip added up ([All trips](../all-trips.md)) |
| `/api/board` | [State of the board](../board-status.md), NAS only |

How an answer is made: [`nas/open-a-trip.md`](../nas/open-a-trip.md). Cache and 304:
[`nas/http-request.md`](../nas/http-request.md).
