# Pages of the dashboard

What the tracks and their figures cover. Stats follows the selection only, never the zoom.

```mermaid
stateDiagram-v2
    direction LR
    state "Whole trip" as Whole
    state "Zoom" as Zoom
    state "Selection" as Selection
    [*] --> Whole
    Whole --> Zoom: drag on the overview
    Zoom --> Whole: double-click
    Whole --> Selection: drag on a track
    Zoom --> Selection: drag on a track
    Selection --> Whole: Esc [no zoom]
    Selection --> Zoom: Esc [zoom]
```

## Dashboard

`dash.js`, `cluster.js`, `gauges.js`.

| Block | Content |
|---|---|
| Dials (`DIALS`) | Rev counter 0 to 7000 rpm, speedometer 0 to 220 km/h; notch at the maximum of the window |
| Telltales (`LAMPS`) | Groups Stop, Check, Lights. Red warning: filled and ringed; orange: filled; light: outline. Signal missing from the trip: dimmer, said in the tooltip |
| Trip computer (`TRIP_ROWS`) | The car's own figures, since its last reset; instant consumption above 30 km/h; the range is computed (fuel over average). Tank in 10 blocks for 50 L, odometer, outside temperature |
| Add-on gauges | Boost and its target, coolant, voltage and battery current, consumption, power and torque; above four of them, the last 60 s (`drawRecent`) |
| Acceleration ball, pedals, engine load | ±0.6 g |
| Tracks | Picked by a click on a dial or a gauge, remembered; two measures of the same unit can share one (`PICK`) |

- SERVICE or STOP is the framed trace, amber or red (`vehicle_warning`). The door lamp covers doors, tailgate and
  bonnet. During the car's lamp check (`lamp_check`), every lamp lights up.
- **Clutch**: the car only has two switches. The bar reads the floor switch (`clutch_full`): 0 or 100 %;
  `clutch_touch` is a state.

## Measures

One section per `group` of the catalogue (`GROUPS`). The curve takes the `form` of the signal (`FORMS`):

| Form | Drawn as | For |
|---|---|---|
| (default) | Area | |
| `signed` | Around zero, negative part hatched | power, torque, accelerations, steering, current |
| `ref` | Against its dashed setpoint, gap hatched while below | boost, battery voltage |
| `switch` | Filled while on | clutch floor switch |
| `step` | Scale fitted to the window, change in the corner | odometer, tank, oil change, soot |
| `cloud` | Dots and their median | instant consumption, A/C pressure |

Thresholds of the catalogue are hatched zones. **States** come last, one chip each: value that stands out = darker
border and "●"; value without a label = "–".

## Stats

| Block | Rule |
|---|---|
| Trip in time (`Span.phases`) | Moving, idling, injection cut (hatched, first), engine off; length written from 30 s of idling |
| Speed | Columns of 5 km/h (`SPEED_STEP`), the first one in grey; mean while moving dashed |
| Time per band | rpm, pedal, boost, 6 bars at most so that they never run into one another; empty first and last bands hidden |
| Ranges | p05 to p95 box, median, min, max, shape of the distribution (`SHAPE_SLICES`, height as a square root) |
| g-g diagram | Time per 0.02 g cell; dashed circle: 95 % of the time |
| Driver actions | Stops of 5 s at least (`STOP_MIN_S`), longest idling, km between stops, clutch, reverse gear; "–" without the frame |

A selection limits everything to itself.

## Diagnostics

- Samples, misses, refusals, error frames, version of the definitions (and the `redecode` command if it changed), raw
  signals in their original unit, events.
- **"⚠ polling" mark** (`silenced`): a request that answered was paused or dropped by the board, or the board could
  not send for 5 s or more. Episodes are listed in a table.
- Signals table: a click on a header sorts, the filter keeps the rows that hold every word; both carry over from one
  trip to the next.
- Misses and refusals come from the original session, not from a `.redecode.sqlite`.
