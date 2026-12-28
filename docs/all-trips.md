# All trips: totals across every trip

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    actor Browser
    participant C as :TripRoutes
    participant A as :TripAnswers
    participant R as :TripRenderer
    participant S as :TripPages
    participant T as :TotalsStore

    Browser->>C: GET /api/overall
    Note over C,A: an answer kept for these trips is sent at once
    C->>A: of_all(trips)
    A->>R: of_all(trips)
    R->>S: all_trips(trips)
    loop each finished trip
        S->>T: find(trip)
        T-->>S: TripTotals, or None
        opt first time this version is seen
            S->>T: save(trip, totals)
        end
    end
    S-->>R: TripsOverview
    C-->>Browser: JSON
```

Code: [`domain/analysis`](nas/classes/domain-analysis.md#all-trips),
[`application/answers`](nas/classes/application-answers.md), [`infrastructure/tripcache`](nas/classes/infrastructure-tripcache.md).
Page: `alltrips.js` (`renderAll`).

## What is counted

| Block | Rule |
|---|---|
| Trips | Finished, 0.2 km at least; the others are counted in the header only |
| Totals | Distance, odometer (unrecorded trips included), driving, engine running, idle, fuel cut-off |
| Average consumption | Litres ÷ km of the trips whose fuel is known: counter `66A` (80 mm³ per count), otherwise injected quantity; the number of the latter is shown |
| Eco mode | Weighted by the time the mode is known |
| Distribution | Of the measure chosen in the ranges, from their shape |
| Engine map | Added up; time per cell |
| Records | Longest trip and drive, top speed, consumption over 3 km or more (`RECORD_MIN_KM`), coldest start |
| Habits | Trips per weekday, then per starting hour |
| Consumption by distance | One point per trip, distance on a logarithmic scale; blue for a cold start (coolant under 50 °C, `WARM_START_C`), orange for a warm one |
| Ranges | Lowest, p05, median, p95, highest, average; the tooltip tells how many trips have the signal |

A click on a record, a point, a lowest or a highest value opens the trip, at that instant if there is one.

## Adding up without rereading

| What | How |
|---|---|
| Percentiles | Each trip keeps its time per bin (`ValueBins`, `PERCENTILE_STEP`); bins add up, precision half a bin |
| Engine map | Fine bins (5 Nm, 2 %, 0.05 bar) grouped in whole packs, 16 rows at most; axis: the quantity most trips have, torque first |
| Extreme instants | Rounded to the millisecond, like the curves |
| Memory | Samples read here do not push the last trips opened out of memory (`series_once`) |

What is kept on disk, and when it goes stale: [`performance.md`](performance.md#what-is-kept).
