# How the web page works

JavaScript modules served as they are written: no library, no build step. Each one names what it takes from the others,
and only from those on its left. They share one state, `S` (`state.js`).

```mermaid
flowchart LR
    BASE["state.js<br/>dom.js<br/>icons.js<br/>formats.js"] --> DATA["values.js<br/>tooltip.js"] --> DRAW["plot.js<br/>gauges.js<br/>lamps.js"]
    DRAW --> VIEW["view.js<br/>trips.js<br/>playback.js"] --> PAGES["dash.js<br/>measures.js<br/>stats.js<br/>alltrips.js<br/>diagnostics.js"]
    PAGES --> INPUT["pointer.js<br/>board.js"] --> APP["app.js"]
```

| Modules | Role |
|---|---|
| `theme.js` | Theme, before the stylesheet: the only plain script, as a module would run too late |
| `state.js`, `dom.js`, `icons.js`, `formats.js` | The state and its types; elements and requests; drawings; numbers, times and names |
| `values.js` | The open trip: a signal at an instant, a measure from its sources, its figures over a span |
| `tooltip.js` | Help on hover |
| `plot.js` | Canvas: every curve |
| `gauges.js`, `lamps.js` | Bars, ball, figures; telltales |
| `view.js`, `trips.js`, `playback.js` | Page shown, frame loop, link; trip list and loading; position, selection, zoom |
| `dash.js`, `measures.js`, `stats.js`, `alltrips.js`, `diagnostics.js` | One page each |
| `pointer.js`, `board.js` | Mouse and touch on the curves; board button |
| `app.js` | The start: the only module that acts when it loads. It gives `view.js` the pages, as they use it |

`index.html` asks for all of them at once (`modulepreload`): the browser would otherwise discover them one layer after
another.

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
