# From the bus to a measurement

The same code decodes the recordings of the board and those of the laptop.

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    participant M as :TripMaker
    participant T as domain/decoding.py
    participant I as :PassiveIsoTp
    participant D as :Decoder
    participant S as domain/describing.py
    participant F as :TripFolder

    M->>T: decode_trip(records, origin, defs)
    loop each frame of the trip
        T->>I: feed(can_id, data)
        opt diagnostic answer complete
            T->>D: decode(ts, payload)
            D-->>T: samples, events
        end
        T->>D: decode_broadcast(ts, can_id, data)
        D-->>T: samples, events
    end
    T-->>M: DecodedTrip
    M->>S: describe(trip_id, trip, defs, revision)
    S-->>M: TripDescription
    Note over M: answers of the pages, totals
    M->>F: save(trip)
```

| Frame | Read as | Gives |
|---|---|---|
| `7E8` to `7EF`, service `41` | Mode 01: PID | sample |
| service `62` | UDS 22: DID | sample |
| service `49` | Mode 09: VIN, CALID | event |
| service `43` | Mode 03: faults | event |
| service `7F` | Refusal | event |
| id listed under `broadcast` | Broadcast value, at `min_period` or on every change | sample |
| other | Nothing: kept in the recording only | |

Formulas come from `definitions.yaml` and are evaluated on their syntax tree, without `eval`. A sample can trigger a
**derived** signal (boost, L/100 km, power).

## From a signal to a measure

A `Measure` (`domain/analysis/measure_catalog.py`) holds its `MeasureSource`s in order; the first signal present in the
trip is used. Battery: frame `4AC`, otherwise PID `42`, otherwise no tile. List:
[`dashboard-measures.md`](../dashboard-measures.md).

Code: [`domain/signals`](classes/domain-signals.md), [`domain/decoding`](classes/domain-decoding.md),
[`domain/describing`](classes/domain-describing.md), [`domain/analysis`](classes/domain-analysis.md).
