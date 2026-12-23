# Stats tab

What each measure did since the program started, about when the unit was switched on. It counts even while hidden.

```mermaid
flowchart LR
    IN["Values"] -->|"live ticks only"| BINS["240 counters<br/>a measure, in ms"]
    IN --> TRACE["Trace: lowest, highest<br/>280 columns"]
    IN --> DIR["Accelerations<br/>24 directions"]
    BINS --> ROWS["Bands, median"]
    ROWS --> VIEW["Picture, every second"]
    TRACE --> VIEW
    DIR --> VIEW
```

| Place | Shows |
|---|---|
| Header | Time, distance, fuel left or the state word, clock |
| Top left | Whole trip for one measure; a tap shows the next one |
| Top right | In each direction, the acceleration not exceeded 95 % of the time; the four extremes |
| Rows | Power, torque, load, boost, consumption, coolant, battery, charge |

In a row: the band is brighter where more time was spent, the white line is the median, the diamond the average.

| Rule | Why |
|---|---|
| Time counts only between two live ticks less than 2 s apart | A gap is not a value |
| Columns of 1 s, folded in two when the trace is full | Fixed memory, any length of trip |
| Average consumption: fuel over distance, above 10 km/h | The mean of the readings would be wrong |

Code: `src/stats_view.c`, drawn by `src/stats_draw.c`.
