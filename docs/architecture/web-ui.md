# How the web page works

Plain scripts, no library, no build step, one shared state `S` (`base.js`). They load in this order:

```mermaid
flowchart LR
    T["theme.js"] --> B["base.js"] --> P["plot.js<br/>gauges.js<br/>lamps.js"]
    P --> D["dash.js<br/>measures.js<br/>stats.js<br/>alltrips.js<br/>diagnostics.js"] --> V["trips.js<br/>view.js<br/>pointer.js"]
    V --> A["app.js"] --> X["board.js"]
```

| Scripts | Role |
|---|---|
| `theme.js` | Theme, before the stylesheet |
| `base.js` | State, formats, icons, tooltips |
| `plot.js` | Canvas: every curve |
| `gauges.js`, `lamps.js` | Bars, ball, figures; telltales |
| `dash.js`, `measures.js`, `stats.js`, `alltrips.js`, `diagnostics.js` | One page each |
| `trips.js`, `view.js`, `pointer.js` | Trip list; page registry, frame loop, link; mouse and touch |
| `app.js`, `board.js` | Start; board button |

## One frame

A page is built once (`render`); each frame then only writes values.

```mermaid
stateDiagram-v2
    state "Waiting for a frame" as Wait
    state "Values, bars, alerts" as Values
    state "Canvases that changed" as Canvas
    state "Bottom bar, link" as Bar
    [*] --> Wait
    Wait --> Wait: paused, nothing new
    Wait --> Values: tick [playing, or something moved]
    Values --> Canvas
    Canvas --> Wait
    Canvas --> Bar: [200 ms since the last one]
    Bar --> Wait
```

The trip list is read again every 3 s while the page is visible. The neighbours of the open trip load when idle.
Speed: [`performance.md`](../performance.md). Pages: [`dashboard.md`](../dashboard.md).
