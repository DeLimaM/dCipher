# Where a trip starts and ends

```mermaid
stateDiagram-v2
    direction LR
    state "Published, can reopen" as Settled
    [*] --> Open: frame [engine ≥ 300 rpm]
    Open --> Published: frame [engine off for 2 min]
    Open --> Settled: tick [nothing received for 150 s]
    Settled --> Open: piece [same capture, under 2 min after the last engine speed]
    Settled --> Published: new capture
    Published --> [*]
```

| Rule | Value | Where |
|---|---|---|
| Engine running | 300 rpm | `TripCutter`, `RPM_RUNNING` |
| Engine off, or data missing, that ends a trip | 2 min | `TripCutter`, `CUT_AFTER_S` |
| Kept after the last engine speed | 5 s | `TripCutter`, `TAIL_S` |
| Time going back, that ends a trip | 1 s | `TripCutter`, `BACKWARDS_S` |
| Capture starting before the last frame of the open trip, that ends it | 1 s | `CaptureStore`, `BACKWARDS_S` |
| Silence of the board, that settles a trip | 150 s | `CaptureStore`, `SETTLE_SECONDS` |

- A power cut does not end a trip: the next capture continues it if it starts in time.
- A capture of an earlier boot, without the board's time, is dated on its reception: it never joins the open trip.
- Reopened, a trip keeps its identifier and is written again whole.
- Frames before the engine starts stay in the capture, not in the trip.
- The database of an open trip uses a classic journal, not WAL: the dashboard reads it from a read-only mount.
- Trips already published are not cut again when a rule changes.

How a capture is dated: [`dating.md`](dating.md). Who calls what: [`reception.md`](../reception.md).
