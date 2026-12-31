# Where a trip starts and ends

```mermaid
stateDiagram-v2
    direction LR
    state "No trip" as Idle
    state "Trip" as Open
    [*] --> Idle
    Idle --> Open: frame [engine ≥ 300 rpm]
    Open --> Idle: frame [engine off for 2 min]
    Open --> Idle: next capture [2 min after the last engine speed]
    Open --> Idle: time going back
```

| Rule | Value | In `domain/cutting.py` |
|---|---|---|
| Engine running | 300 rpm | `RPM_RUNNING` |
| Engine off, or data missing, that ends a trip | 2 min | `CUT_AFTER_S` |
| Kept after the last engine speed | 5 s | `TAIL_S` |
| Time going back, in a capture or from one to the next, that ends a trip | 1 s | `BACKWARDS_S` |

- A power cut does not end a trip: the next capture continues it if it starts in time.
- A capture dated on its reception never joins another: its date is a guess.
- Frames before the engine starts stay in the archive, not in the trip.

## Going through the archive again

Each run goes through the archive from a **resume point**, the last capture before which no trip can change, and finds
the same trips, longer if more has arrived.

| What | How |
|---|---|
| A trip keeps its identifier | `data/cuts/<card>.json` keeps the name given to `<capture>-<ms of its first engine speed>`, which no date moves |
| A capture dated better than before joins the previous trip | The trip it had made is removed |
| A rule changes | It serves the trips after the resume point; without `data/cuts/`, the whole archive is cut again, under new names |

How a capture is dated: [`dating.md`](dating.md). Who calls what: [`reception.md`](../reception.md).
