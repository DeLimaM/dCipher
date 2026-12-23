# Dashboard on the MediaNav (`dash.exe`)

Three full-screen tabs and a bar at the bottom: home, Drive, Stats, Debug. Started with the car, it stays hidden until a
tap on [its tile](tile.md).

```mermaid
stateDiagram-v2
    state "Hidden" as Hidden
    state "Drive" as Drive
    state "Stats" as Stats
    state "Debug" as Debug
    [*] --> Hidden: started by the unit
    Hidden --> Drive: tap on the tile
    Drive --> Stats: bar
    Stats --> Debug: bar
    Debug --> Drive: bar
    Drive --> Hidden: home button
    Hidden --> [*]: key pulled out
```

From any tab, the bar reaches the others and the home button hides the dashboard. A tap on the tile opens the last tab
shown.

| Tab | For |
|---|---|
| [Drive](drive.md) | While driving: what the instrument cluster does not show |
| [Stats](stats.md) | Since the start: how each measure spent its time |
| [Debug](debug.md) | How fresh the values are, and what slows them |

## State of the values

```mermaid
stateDiagram-v2
    state "NO FILE or BAD FILE" as None
    state "Live" as Live
    state "STALE" as Stale
    state "NO DATA" as NoData
    [*] --> None
    None --> Live: first good record
    Live --> Stale: 2 s without a new record
    Stale --> NoData: 5 s without a new record
    Stale --> Live: new record
    NoData --> Live: new record
```

Not live: values in grey, histories stopped, targets gone, and the word says why. Every state has its word; colour only
repeats it.

## Rhythm

| Task | Every |
|---|---|
| Read [`values.txt`](values-file.md), shown | 25 ms, half the time between two records |
| Read it, hidden | 100 ms: Stats goes on counting |
| Look at the screen for the [tile](tile.md) | 250 ms |
| Update Stats and Debug | 1 s |

## Log

`NAME.log`, next to the program: start, state changes, tabs, read failures, one `seq` line every 100 records, screen
checks, GPU. The [key](../key/README.md) reads it back.
