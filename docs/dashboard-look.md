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

`theme.js` loads before the stylesheet. Tokens in `:root` (`--ground`, `--card`, `--ink`, `--c-<type>`), each holding its
light and its dark value (`light-dark()`, a test checks it); a change reads the colours again for the canvases
(`readColors`).

The look is that of dTour, the interface of the car's screen: a rail, large rounded cards without borders or shadows,
one font, colour kept for the measures and for what is wrong. The two share no file.

## Forms

| What | Form |
|---|---|
| A value now | A figure and its bar (`gauge`), from zero; a mark for the setpoint. Slow values: a figure and their last minute (`figure`) |
| A value in time | Mean as a line, lowest to highest around it (`drawLane`); one capsule per slice on Measures (`drawCard`) |
| A distribution | Bars; usual range (90 % of the time) and median on one line |
| What is wrong | A named pill, red or orange, in the header; nothing when all is well |

## Sizes

Everything is in `rem`: `html { font-size: clamp(13px, min(100vw / 120, 100vh / 67.5), 19px) }`, 14 px under 1100 px wide.

| Screen | Layout |
|---|---|
| Computer, 1920 × 1080 to 2560 × 1440 | Same proportions; Dashboard, Stats and All trips fit without scrolling, Measures and Diagnostics scroll inside the view |
| 701 to 1100 px wide | Cards stacked, scroll inside the view |
| Phone, 700 px wide or less | One column, pages at the bottom of the screen as icons, short date |
| Phone in landscape, 500 px high or less | Slim rail with icons only |

## Touch

- Hover styles only with a mouse or a pen: a tap leaves nothing highlighted.
- On a curve, a horizontal drag selects, a vertical one scrolls (`touch-action: pan-y`).
- Targets of 44 px at least on a phone.

## Font

Figtree, as dTour: figures of equal width where values are live (`tabular-nums`), so they do not jitter. Embedded as one
woff2 with every weight (OFL, `Figtree.LICENSE`).

## Tooltips

`data-tip` on any element: shown after 300 ms of hover (never a tap), at once from one mark of a chart to the next, or on
keyboard focus; below the element or above it when space is short; gone on scroll, click, dialog closing and render.
