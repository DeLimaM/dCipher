# Dating a trip

The board has no set clock. Each source is tried in order; the first that can tell wins.

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    participant R as :ArchiveToTrips
    participant K as :ClockCalibrationFile
    participant U as :ArchiveCutter
    participant D as domain/dating.py

    R->>K: read()
    K-->>R: ClockCalibration
    R->>U: «create»
    R->>U: cut(captures, resume)
    loop each capture
        U->>D: date_capture(capture, arrival, calibration)
        D-->>U: TripTime
        U->>D: chain(when, boot_id, previous_boot, previous_end)
        D-->>U: TripTime, moved if it follows the previous capture
    end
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
| First sectors of a capture received | NAS time at the start of the request kept beside the capture: neither a slow upload nor a later run shifts `same_boot` |
| Time anchor received after the start of the capture | The whole capture is dated on it, and its trip made again |
| Trip dated by `anchor` or `same_boot` | Vehicle counter calibrated again (`status/clock.json`): it drifts |
| Older trip sent again | Calibration kept, unless it is off by more than a day (counter reset) |
| Capture of the resume point | Keeps its date, whatever the calibration has become, unless its anchor came since |

Time from the vehicle counter (frame `350`) = offset + minutes × 60; a built-in offset serves until the first
calibration.
