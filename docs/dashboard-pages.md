# Pages of the dashboard

What the tracks and their figures cover. Stats follows the selection only, never the zoom.

```mermaid
stateDiagram-v2
    direction LR
    state "Whole trip" as Whole
    state "Zoom" as Zoom
    state "5 min or 1 min around the playback" as Follow
    state "Selection" as Selection
    [*] --> Whole
    Whole --> Zoom: drag on the overview
    Zoom --> Whole: double-click, Whole trip
    Whole --> Follow: button
    Follow --> Whole: Whole trip
    Follow --> Zoom: drag on the overview
    Whole --> Selection: drag on a track
    Selection --> Whole: Esc
```

A selection can also be made in a zoom or around the playback; Esc goes back to it. Around the playback, the figures
beside the tracks stay those of the whole trip.

## Dashboard

`dash.js`, `gauges.js`, `lamps.js`.

| Block | Content |
|---|---|
| Speed, ball of the accelerations | Last 3 s behind the ball, ±1 g (`BALL_G`), where the weight goes: up when braking, right in a left turn; the mean of half a second on both sides (`BALL_STEADY`), without what shakes the car. The tracks show the samples |
| Bars (`BAR_SCALE`) | Engine speed, power, torque and boost with their setpoint, pedals, engine load: fixed scales, from zero |
| Coolant, battery, consumption | The last minute beside the figure (`drawRecent`); a sign beyond a threshold of the catalogue. No consumption under 5 km/h (`WHILE_MOVING`) |
| Fuel and trip computer | The car's own figures since its last reset; the range is computed (fuel over average); 50 L tank |
| Telltales (`LAMPS`) | The lit ones only, in the header: Stop red, Check orange, lights neutral; the button lists them all, "No signal" for those the trip lacks |
| Tracks | Picked by a click on a gauge, remembered; two measures of the same unit can share one (`PICK`), the second one dotted |

- A trip opens at 0:00. Until the first frames, the gauges show the first value of each signal, if it comes within a
  second (`FIRST_WAIT`); a dash otherwise.
- SERVICE or STOP is the vehicle warning, orange or red (`vehicle_warning`). The door lamp covers doors, tailgate and
  bonnet. During the car's lamp check (`lamp_check`), one pill says so.
- **Clutch**: the car only has two switches. The bar reads the floor switch (`clutch_full`): 0 or 100 %;
  `clutch_touch` is a state.
- Pointer over a track: the values of every track at that instant; the gauges stay at the playback.

## Measures

`measures.js`. One section per `group` of the catalogue (`GROUPS`), only with what the trip recorded.

| Kind | Shown as |
|---|---|
| Moves | Card: value now, lowest to highest, one capsule per slice of the trip |
| `counter`, or within two steps of its last digit | Tile: value now, change over the trip |
| `ref` of another measure (setpoint) | "target" on the card of that measure |
| Four wheels | One card |
| **States** | Those that changed, filled in time while they stand out (`on`); then the others |

Pointer over a card: every value of the page at that instant.

## Stats

| Block | Rule |
|---|---|
| Key figures | Compared with all trips |
| Trip in time (`Span.phases`) | Mean speed in columns, stops of 3 s at least (`STOP_SHOWN_S`), injection cuts |
| Distribution | Of the measure chosen in the ranges, 24 slices (`SHAPE_SLICES`) from lowest to highest; paler out of p05 to p95 |
| Ranges (`RANGE_ROWS`) | p05 to p95, median, lowest, average, highest; a click on a row chooses it |
| Engine map | Time per cell, the longer the stronger |
| Forces | Time per 0.02 g cell, the same way round as the ball; circle: 95 % of the time |
| Driving | Stops of 5 s at least (`STOP_MIN_S`), longest one, km between stops, clutch, reverse gear; "–" without the frame |

A selection limits everything to itself.

## Diagnostics

- Samples, misses, refusals, error frames, version of the definitions (and the `redecode` command if it changed), raw
  signals in their original unit, events.
- **"⚠ polling" mark** (`silenced`): a request that answered was paused or dropped by the board, or the board could
  not send for 5 s or more. Episodes are listed in a table.
- Signals table: a click on a header sorts, the filter keeps the rows that hold every word; both carry over from one
  trip to the next.
- Misses and refusals come from the original session, not from a `.redecode.sqlite`.
