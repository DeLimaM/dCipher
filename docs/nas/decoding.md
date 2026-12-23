# From the bus to a measurement

The same code decodes the laptop's recordings, the board's trips and `redecode`.

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    participant T as infrastructure/sessions/decoding.py
    participant F as :FrameRecorder
    participant R as :RawLog
    participant I as :PassiveIsoTp
    participant D as :Decoder
    participant B as :SessionDb

    loop each frame of the trip
        T->>F: handle(frame)
        F->>R: write(frame)
        F->>I: feed(can_id, data)
        opt diagnostic answer complete
            F->>D: decode(ts, payload)
            D-->>F: samples, events
            F->>B: add(samples, events)
        end
        F->>D: decode_broadcast(ts, can_id, data)
        D-->>F: samples, events
        F->>B: add(samples, events)
    end
```

| Frame | Read as | Gives |
|---|---|---|
| `7E8` to `7EF`, service `41` | Mode 01: PID | sample |
| service `62` | UDS 22: DID | sample |
| service `49` | Mode 09: VIN, CALID | event |
| service `43` | Mode 03: faults | event |
| service `7F` | Refusal | event |
| id listed under `broadcast` | Broadcast value, at `min_period` or on every change | sample |
| other | Nothing: kept in the raw log only | |

Formulas come from `definitions.yaml` and are evaluated on their syntax tree, without `eval`. A sample can trigger a
**derived** signal (boost, L/100 km, power).

## From a signal to a measure

A `Measure` (`domain/analysis/measure_catalog.py`) holds its `MeasureSource`s in order; the first signal present in the
trip is used. Battery: frame `4AC`, otherwise PID `42`, otherwise no tile. List:
[`dashboard-measures.md`](../dashboard-measures.md).

Code: [`domain/signals`](classes/domain-signals.md), [`domain/analysis`](classes/domain-analysis.md),
[`infrastructure/sessions`](classes/infrastructure-sessions.md).
