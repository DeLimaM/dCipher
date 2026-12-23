# Dating a trip

The board has no set clock. Each source is tried in order; the first that can tell wins.

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    participant S as :CaptureStore
    participant R as :ReceptionStorage
    participant C as :ClockCalibrationFile
    participant D as domain/dating.py

    Note over S,R: a new capture calls the function given by the storage
    R->>C: read()
    C-->>R: ClockCalibration
    R->>D: date_trip(trip, arrival, calibration)
    D-->>R: TripTime
    R-->>S: TripTime
    S->>D: chain(when, boot_id, previous_boot, previous_end)
    D-->>S: TripTime, moved if it follows the previous capture
```

| Order | Source | When it can tell | Time given |
|---|---|---|---|
| 1 | `anchor` | time written by the board, after 2020, at most 1 h ahead | exact |
| 2 | `same_boot` | same boot of the board as at reception | NAS time - uptime |
| 3 | `vehicle_clock` | vehicle minute counter, at most 2 years old, at most 1 h ahead | to the minute |
| 4 | `reception` | always | approximate, never joined to another capture |
| then | `chained` | date from `vehicle_clock`, within 90 s of the end of the previous capture, recorded by another boot | previous end + 4 s |

Code: [`domain/dating`](classes/domain-dating.md).

## Rules

| When | What happens |
|---|---|
| Chunk received | NAS time taken at the start of the request: a slow upload does not shift `same_boot` |
| Trip dated by `anchor` or `same_boot` | Vehicle counter calibrated again (`status/clock.json`): it drifts |
| Older trip sent again | Calibration kept, unless it is off by more than a day (counter reset) |
| Trip published | Each capture dated again on an anchor that came later, if within 90 s; a `chained` one follows the previous one's shift |
| Two captures overlap after that | The second is pushed right after the first |
| Cutting state (`data/bus/`) | Keeps the first date: a replay lands on the same trip |

Time from the vehicle counter (frame `350`) = offset + minutes × 60; a built-in offset serves until the first
calibration.
