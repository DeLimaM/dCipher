# Dashboard performance

Life of an answer, from the slowest place to the fastest:

```mermaid
stateDiagram-v2
    direction LR
    state "To compute" as Missing
    state "On disk" as Disk
    state "In memory" as Memory
    state "In the browser" as Browser
    [*] --> Missing: trip ends
    Missing --> Disk: reception, every minute
    Missing --> Memory: request
    Disk --> Memory: request
    Memory --> Browser: response
    Browser --> Browser: 304 [same ETag]
    Memory --> Missing: file, statuses changed
    Disk --> Missing: stale
```

What it goes through: [`nas/open-a-trip.md`](nas/open-a-trip.md).

## What is kept

| Where | What | Stale when |
|---|---|---|
| Memory (`ResponseCache`) | Compressed responses, incomplete trips included | Trip file, statuses |
| Memory (`SeriesCache`) | Samples of the last 4 trips, 2.5 million at most: compact arrays (`empty_curve`), 40 MB | Trip file |
| `<sessions>/.cache/` `*.data.bin`, `*.stats.bin`, `*.events.bin` | Answers of every complete trip, All trips | Trip file, code (`code_fingerprint`), definitions, statuses |
| `*.series.bin` | Samples as numbers, from 300,000 samples | Trip file, code |
| JSON files | Trip descriptions, totals of each trip | Trip file, code |

An incomplete trip is never kept on disk. When something goes stale, the dashboard computes on demand until the
reception has prepared it again, newest trips first.

| Effect | Computed | Kept |
|---|---|---|
| List of 47 trips | ~550 ms | ~10 ms |
| All trips | ~5 s | 2 ms |
| One more trip | its own totals, then ~100 ms for 50 trips | |

Also: statistics grouped by value (`HeldValues`), curves sent as steps (`present_curve`, half the size).
`TripList.find` walks the list, ~1 ms for 60 trips: to revisit with thousands.

## In the browser

| Choice | Where |
|---|---|
| One frame loop, nothing redrawn if nothing moved | `tick`, `view.js` |
| Page built once, then only values written, and only if they change | `render`, `paintFrame`, `setText` |
| Background of a track drawn once, off-screen; a frame adds cursor and selection | `drawLayer`, `plot.js` |
| Sizes given by `ResizeObserver`, never read in a frame | |
| Bottom bar every 200 ms | |
| Stats shown before the comparison with all trips arrives | `renderTripStats` |
| Neighbouring trips loaded when idle, last click wins, polling stopped when hidden | `trips.js` |
| Loading ring after a quarter of a second | `.loading` |

## Measuring

`tools/display_times.py`: every page in Chrome, Firefox and WebKit, on the screens the dashboard is made for.
`tools/bench.sh`: redecoding and endpoints.

Further: headless Chrome over CDP (`--remote-debugging-port`): `Performance.getMetrics`, `devtools.timeline`,
`Emulation.setCPUThrottlingRate` for a phone, `Input.dispatchMouseEvent` for real mouse events. `--disable-gpu` makes
canvas heavier than on a real GPU; `Page.navigate` with only the `#` changed reloads nothing; Firefox:
`layout.frame_rate`.
