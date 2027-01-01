# Dashboard performance

Path of an answer, from the slowest place to the fastest:

```mermaid
stateDiagram-v2
    direction LR
    state "To compute" as Missing
    state "In the trip file" as Disk
    state "In memory" as Memory
    state "In the browser" as Browser
    [*] --> Disk: trip made
    Disk --> Memory: request
    Memory --> Browser: response
    Browser --> Browser: 304 [same ETag]
    Disk --> Missing: code or definitions changed
    Missing --> Disk: made again
    Missing --> Memory: request
```

What it goes through: [`nas/open-a-trip.md`](nas/open-a-trip.md).

## What is kept

| Where | What | Stale when |
|---|---|---|
| Memory (`ResponseCache`) | Compressed responses, 128 MB at most | Revision of the trip |
| Memory (`TripAnswers`) | Samples of the last 2 trips whose part was asked | Revision of the trip |
| `<id>.trip` | Samples, description, totals, the three answers | Code (`TRIP_CODE`, comments left out), definitions |
| `all-trips.gz` | The All trips page | A trip added, removed or changed; code, definitions: the previous page shows until all trips are made again |

When something goes stale, the dashboard computes on demand until the reception has made it again, newest trips first.
On the laptop, `dcipher build` does it.

Also: statistics grouped by value (`HeldValues`), curves sent as steps (`present_curve`, half the size).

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
`tools/bench.sh`: making a trip, and endpoints.

Further: headless Chrome over CDP (`--remote-debugging-port`): `Performance.getMetrics`, `devtools.timeline`,
`Emulation.setCPUThrottlingRate` for a phone, `Input.dispatchMouseEvent` for real mouse events. `--disable-gpu` makes
canvas heavier than on a real GPU; `Page.navigate` with only the `#` changed reloads nothing; Firefox:
`layout.frame_rate`.
