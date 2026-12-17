# Dashboard (`dcipher dash`)

```mermaid
stateDiagram-v2
    direction LR
    state "Trips: one recorded trip" as Trips {
        Dashboard --> Measures
        Measures --> Dashboard
        Measures --> Stats
        Stats --> Measures
        Stats --> Dashboard: click on a moment
    }
    state "All trips: totals" as All
    [*] --> Trips
    Trips --> All: scope
    All --> Trips: click on a record
```

| Page | Shows | Detail |
|---|---|---|
| Dashboard | Car instruments, add-on gauges, up to 4 tracks | [pages](dashboard-pages.md#dashboard) |
| Measures | Every measurement, one card each, then the states | [pages](dashboard-pages.md#measures) |
| Stats | Key figures, trip in time, distributions | [pages](dashboard-pages.md#stats) |
| Diagnostics (link icon, from any page; a second click goes back) | Samples, misses, refusals, raw signals, events | [pages](dashboard-pages.md#diagnostics) |
| All trips | Totals, records, week, ranges | [`all-trips.md`](all-trips.md) |

Measurements, sources, colours: [`dashboard-measures.md`](dashboard-measures.md). Themes, sizes, touch:
[`dashboard-look.md`](dashboard-look.md). Server: [`nas/open-a-trip.md`](nas/open-a-trip.md). Speed:
[`performance.md`](performance.md).

## Rules

- **Read-only server**: databases opened with `mode=ro`, `127.0.0.1` by default, no path to the bus.
- No library, no network: everything is drawn on canvas.
- **Icons first**: explanations sit in tooltips, never as sentences on the page.
- A trip still being received, or cut off, carries the **incomplete** mark and is not added to All trips; it is read
  again only when opened again.

## Screen

| Zone | Content |
|---|---|
| Header | Logo, scope (a second click opens the trip selector), open trip with ‹ ›, pages, link (throughput, opens Diagnostics), [board](board-status.md) on the NAS, theme |
| Bottom bar | Play, clock, replay speed (×0.25 to ×32), overview of the trip |

| Gesture | Effect |
|---|---|
| Drag on the overview | Zoom, 2 s at least; click outside recentres, double-click = whole trip |
| Drag on a track | Selection: tracks and Stats then apply to it; Esc clears |
| Click on a min or a max | Jumps to that instant |
| Space, `/`, arrows, `T`, Esc | Play, selector, 5 s (Shift: 30 s), theme, close |

Shareable link: `#s=<trip>&page=<page>&t=<s>&v=<speed>&sel=a,b&zoom=a,b`, seconds from the start of the trip, or
`#scope=all`. Older forms are still read (`OLD_TABS`, `view.js`).

## Checking

| Tool | Checks |
|---|---|
| `tests/js/` | Pure functions of `base.js` and `dash.js`, in Node |
| `tests/dashboard/` | Scripts served, pages, measurements, telltales, colours, no scrolling |
| `tools/screenshots.sh` | Every page, to compare before and after |
