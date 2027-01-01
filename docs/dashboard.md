# Dashboard (`dcipher dash`)

```mermaid
stateDiagram-v2
    direction LR
    state "One recorded trip" as Trips {
        Dashboard --> Measures
        Measures --> Dashboard
        Measures --> Stats
        Stats --> Measures
        Stats --> Dashboard: click on a moment
    }
    state "All trips: totals" as All
    [*] --> Trips
    Trips --> All: rail
    All --> Trips: click on a record, or rail
```

| Page | Shows | Detail |
|---|---|---|
| Dashboard | Values now, trip computer, lit telltales, up to 4 tracks | [pages](dashboard-pages.md#dashboard) |
| Measures | Every measurement the trip recorded, then the states | [pages](dashboard-pages.md#measures) |
| Stats | Key figures against all trips, trip in time, distributions | [pages](dashboard-pages.md#stats) |
| Diagnostics | Samples, misses, refusals, raw signals, events | [pages](dashboard-pages.md#diagnostics) |
| All trips | Totals, records, habits, ranges | [`all-trips.md`](all-trips.md) |

Measurements, sources, colours: [`dashboard-measures.md`](dashboard-measures.md). Themes, sizes, touch:
[`dashboard-look.md`](dashboard-look.md). Server: [`nas/open-a-trip.md`](nas/open-a-trip.md). Speed:
[`performance.md`](performance.md).

## Rules

- **Read-only server**: trip files opened read-only, `127.0.0.1` by default, no path to the bus.
- No library, no network: curves on canvas, the rest in HTML.
- **Names, not sentences**: explanations sit in tooltips. What a trip did not record is absent, without a word.
- Every trip shown is over: a trip appears once the board has sent it, never while it is being driven.

## Screen

| Zone | Content |
|---|---|
| Rail (at the bottom on a phone) | Pages, Diagnostics, [board](board-status.md) on the NAS, theme |
| Header | Open trip (a click opens the list) with ‹ ›; on the Dashboard, the lit telltales |
| Bottom bar | Play, clock, replay speed (×0.25 to ×32), overview of the trip |

| Gesture | Effect |
|---|---|
| Drag on the overview | Zoom, 2 s at least; click outside recentres, double-click = whole trip |
| Drag on a track | Selection: tracks and Stats then apply to it; Esc clears |
| Click on a min or a max | Jumps to that instant |
| Space, `/`, arrows, `T`, Esc | Play, selector, 5 s (Shift: 30 s), theme, close |

Shareable link: `#s=<trip>&page=<page>&t=<s>&v=<speed>&sel=a,b&zoom=a,b&follow=<s>`, seconds from the start of the trip, or
`#scope=all`. Older forms are still read (`OLD_TABS`, `view.js`).

## Checking

| Tool | Checks |
|---|---|
| ESLint, `tsc` | The modules and the types written in their comments; nothing is compiled |
| `tests/js/` | Formats, values, curves, gauges, cards, trip list, in Node |
| `tests/shared/` | Examples of measures that the page and the server must read alike |
| `tests/dashboard/` | Scripts served, pages, measurements, telltales, colours, no scrolling |
| `tools/screenshots.sh` | Every page, to compare before and after |
