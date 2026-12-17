# Dashboard performance

Design choices that keep playback smooth and NAS responses fast.

## Rendering in the browser

- **A single frame loop** (`tick`, `view.js`): nothing is redrawn if nothing moved (`S.dirty`, playback running).
  Building the page (`render`) and drawing each frame (`paintFrame`) are separate: a frame only writes values into
  nodes looked up once (`afterRender`, attributes `data-val`, `data-bar`, `data-st`…), and text is written only when it
  changes (`setText`, `setHidden`).
- **Tracks in two layers** (`plot.js`): the background (grid, axes, curves) is drawn into an off-screen canvas
  (`canvas._base`), redone only when its key changes (size, theme, data, window to the pixel); each frame only copies
  that background and then draws the cursor and selection. The overview (`gauges.js`) works the same way.
- **Sizes tracked by `ResizeObserver`**, never read on every frame.
- **Bottom bar**: repainted at most every 200 ms during playback.
- **Track min, median, mean, max** (`rangeStats`): cached per measurement, range and data version.
- **Navigation**: neighbouring trips are preloaded when idle, the last click wins whatever the order of responses,
  polling is suspended while the page is hidden.

## Server responses

- **`ResponseCache`** (`web/http/response_cache.py`): finished trips, 128 MB at most, key = file + version (`stamp`)
  + current statuses, so never served after a `redecode --overwrite` nor after an `unseen` status is lifted. Only the
  compressed form is kept. The last 4 trips (2.5 million samples at most) keep their measurements in memory for range
  statistics. An incomplete trip is cached per version like the others: each received chunk gives it a new `stamp`.
- **gzip and ETag** on everything (`no-cache`: always revalidated, never stale, including after a deployment).
- **Answers ready before they are asked** (`PrepareAnswers`, `TripAnswers`): the reception service computes the curves, statistics
  and diagnostics of every complete trip and keeps them compressed in `<sessions>/.cache/` (`*.data.bin`,
  `*.stats.bin`, `*.events.bin`). The dashboard only sends them: a trip of two hours opens like one of ten minutes.
  The key covers the trip file, the code, the definitions and their statuses; when one changes, the dashboard computes
  on demand until the service has written the new answers, the newest trips first.
- **Samples of long trips** (`*.series.bin`, from 300,000 samples) kept as raw numbers: a selection is computed without
  reading the database.
- **Statistics grouped by value** (`HeldValues`): a signal takes far fewer values than it has samples.
- **Curves as steps** (`TripDataPresenter`, `fromSteps` in `trips.js`): whole numbers, each the difference from
  the one before; less than half the size of the plain numbers once compressed.
- **Loading ring** (`.loading`, `.main.waiting`): shown after a quarter of a second without an answer.
- **Trip descriptions and All trips** kept on disk in `<sessions>/.cache/` (`infrastructure/tripcache/`, `docs/all-trips.md`):
  a restarted dashboard reads small JSON files instead of querying every database (list of 47 trips: ~550 ms to compute,
  ~10 ms from disk; All trips: ~5 s, 2 ms). An incomplete trip is never stored there.
- Looking up a trip walks the list (`TripList.find`, ~1 ms for 60 trips): linear, to revisit if trips number in the thousands.

## Measuring

`tools/display_times.py` times every page in Chrome, Firefox and WebKit (the engine of Safari) on the screens the
dashboard is made for. To look further: headless Chrome driven over CDP (`--remote-debugging-port`): metrics from
`Performance.getMetrics`, a `devtools.timeline` trace, and `Emulation.setCPUThrottlingRate` to simulate a phone.
`--disable-gpu` makes canvas painting heavier than on a real GPU. During a measurement, `Page.navigate` to the same
page with only the `#` changed reloads nothing. Firefox: `layout.frame_rate` to simulate a fast display.
