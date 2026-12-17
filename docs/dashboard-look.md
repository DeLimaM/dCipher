# Look of the dashboard

```mermaid
stateDiagram-v2
    direction LR
    state "Follows the system" as System
    state "Forced: light or dark" as Forced
    [*] --> System
    System --> Forced: button or T
    Forced --> System: choice = theme of the system
```

`theme.js` loads before the stylesheet. Tokens in `:root` (`--bg`, `--surface`, `--ink`, `--c-<type>`), all redefined
for dark (a test checks it); a change reads the colours again (`readColors`).

## Sizes

Everything is in `rem`: `html { font-size: clamp(13px, min(100vw / 120, 100vh / 67.5), 19px) }`, 14 px on a phone.

| Screen | Layout |
|---|---|
| Computer, 1920 × 1080 to 2560 × 1440 | Same proportions; the page never scrolls, Measures scrolls inside the view |
| 601 to 1100 px wide | Cluster, gauges and tracks stacked, scroll inside the view |
| Phone, 600 px wide or less | One or two columns, a single track, pages scroll |
| Phone in landscape, 500 px high or less | Gauges at a fixed height, pages scroll |

## Touch

- Hover styles only with a mouse or a pen: a tap leaves nothing highlighted.
- On a curve, a horizontal drag selects, a vertical one scrolls (`touch-action: pan-y`).

## Font

B612, drawn for cockpit displays: figures of equal width, so live values do not jitter. Embedded as woff2 (OFL,
`B612.LICENSE`).

## Tooltips

`data-tip` on any element: shown after 300 ms of hover (never a tap) or on keyboard focus, below the element or above
it when space is short; gone on scroll, click, dialog closing and render.
