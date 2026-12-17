# dCipher: dashboard (`dcipher dash`)

Commands, recording, limits: [`application.md`](application.md). Performance: [`performance.md`](performance.md).
All trips: [`all-trips.md`](all-trips.md).

Local server with no added dependency (standard library), UI with no library and no network: everything is drawn
on canvas by `web/dashboard/static/plot.js`, `cluster.js` and `gauges.js`. Databases opened with `mode=ro`, listening on `127.0.0.1`, foreign hosts refused,
**read-only server** (POST and DELETE: 405): no path to the bus. A trip opens once recorded: a trip still being
received by the NAS, or a recording cut off before its end, shows the **incomplete** mark (picker chip and trip list,
`incomplete` in `/api/sessions`), is not added to All trips, and is read again only when opened again.

## Screen

- **English UI, icons first**: every button, key figure or measurement carries an icon (`ICONS`,
  `MEASURE_ICON` in `base.js`); the explanation sits in a tooltip, never as a sentence on the page.
- **Header**: the logo (a rev counter forming the d, needle in orange, `logo.svg` also the tab icon) and the name,
  hidden on narrow or short screens; the **scope** (Trips, one recorded trip, a second click opens the selector; All trips), the open trip with ‹ › for its neighbours, the **pages** (`PAGES` in `base.js`): Dashboard,
  Measures, Stats; on the right the link (throughput, opens Diagnostics), the recording board (NAS only) and the theme.
- **Bottom bar** (trip scope): play, clock, replay speed (×0.25 to ×32, one click moves to the next), and the
  trip **overview**: drag = zoom (2 s at least), click outside the zoom = recentre it, double-click = whole trip.
- **Selection**: drag on a track; the selection chip (or Esc) clears it. Track min, median, mean and max then apply to
  it, and so does Stats.
- **Shareable link**: `#s=<trip>&page=<page>&t=<s>&v=<speed>&sel=a,b&zoom=a,b` (seconds from the start of the
  trip), or `#scope=all`. Old links (`tab=…`, `tab=overall`) are still read (`OLD_TABS`, `view.js`).
- **Keyboard**: space (play), `/` (selector), arrows (5 s, Shift: 30 s), `T` (theme), Esc.

## Pages

- **Dashboard** (`dash.js`, `cluster.js`): on the left, the car's own instruments as cards, like the rest of the
  interface and in both themes: rev counter 0 to 7000 rpm without a red zone and speedometer 0 to 220 km/h, each a
  240° dial whose arc fills up to the value, a notch at the maximum of the window or selection (`DIALS`).
  - **Telltales** (`LAMPS`) in three fixed groups, Stop, Check and Lights (`LAMP_GROUPS`), each with its name. Off,
    they are faint; a red warning is filled and ringed, an orange one filled, a light drawn as an outline in its
    colour, so the severity never rests on the hue alone. The indicators sit in the speedometer's header, the gear
    shift arrows in the rev counter's. Their symbols follow the owner's handbook. The multifunction lamp is the framed
    trace, amber and named SERVICE, or red and named STOP (`vehicle_warning`); the door lamp lights for any door, the
    tailgate or the bonnet. While the cluster runs its lamp check (`lamp_check`), every lamp lights up, as in the
    car. A lamp whose signal is missing from the trip stays dimmer and says so in its tooltip (older trips:
    `redecode`).
  - **Trip computer**: all the pages of the car's one at once (`TRIP_ROWS`): instant consumption (shown above
    30 km/h), average consumption, range, distance, fuel used, average speed, distance to the oil change. Averages,
    distance and fuel are the car's own, since its trip computer was last reset, not the open trip's. The range is
    computed (fuel in the tank over that average): the car's own figure is not on the bus. Below them, the fuel level
    in 10 blocks for the 50 L tank (the last one hatched), the odometer and the outside temperature.
  - On the right, the **add-on gauges**, what the car does not show, one form each: boost manometer with the target
    as a hollow triangle (gap hatched while the turbo lags), coolant thermometer with the catalogue's warning and
    critical thresholds and the temperature at the start, voltmeter with the low threshold hatched and the battery
    current, consumption bar with the trip computer average as a notch and the flow in L/h, power and torque either
    side of zero (engine braking hatched, requested torque as a notch, peak of the window with its instant). Above
    each of these four bars, an unlabelled curve of the last 60 s of the measure up to the cursor, on the bar's scale
    (`drawRecent`), so the card shows the trend and not only the value. Then the
    acceleration ball (lateral, longitudinal, ±0.6 g), clutch, brake and accelerator pedals and the engine load
    (hatched).
  - Below, **up to 4 tracks** picked by clicking (or Enter) on a dial or a gauge, remembered by the browser
    (`dcipher-picked`); a track can overlay two measurements with the same unit (solid then dashed line, `PICK`).
    Each track gives min, median, mean and max of the window or selection; clicking min or max jumps to that
    instant.
- **Measures**: every measurement, one section per `group` of the catalogue, in the order of `GROUPS` (driving,
  pedals, engine, fuel, temperatures, chassis, electrical, trip computer, eco coaching): one card each, named in full
  with its icon and badge, one curve, clickable min and max. The curve takes the **form** of the signal (`form` in
  `MEASURES`, `FORMS`), so the nature of a signal reads before its value: a plain area by default; `signed` around
  zero, the negative part hatched (power, torque, accelerations, steering, current); `ref` against its setpoint
  drawn dashed and named in the plot, the gap hatched while the measure lags below it (boost, battery voltage);
  `switch` filled while on, like a bar code (clutch floor switch); `step` for slow counters, scale fitted to the
  window and the change over it in the corner (odometer, tank, oil change, trip, soot); `cloud` for noisy signals,
  samples as dots and their median (instant consumption, A/C pressure). Fuel flow and instant consumption come
  first from the broadcast 66A counter (`CounterFlow`): its rate over 2 s, dated at the middle of the window, and that
  rate over the mean speed of the same window, none below 5 km/h; the polled quantities only for trips without the
  counter. The injected quantity is the ECU's reading where a trip polled it, otherwise the same counter rate over the
  mean engine speed of the window (rpm / 30 injections a second, diesel at 0.83 kg/L), none below 300 rpm. The MediaNav board computes the flow and the consumption live (`LiveFlow` in `domain/boardtables/`). Warning, critical and low thresholds of the
  catalogue show as hatched zones. The same forms apply to a Dashboard track holding a single measurement. The page scrolls inside the view. Last, the **States**
  section, one text chip per state (gear, pedal switches, lights, doors, A/C...), led by a large icon over both lines:
  the Sandero 2 cluster telltale when there is one (lights, indicators, (!) handbrake, ABS, seatbelt, low fuel,
  engine, preheating, oil, coolant, battery, airbag, ESC, particulate filter, SERVICE / STOP as the framed trace),
  otherwise the usual pictogram. A chip whose value stands out (pressed, open, on, `on` in the catalogue) gets a darker
  border, a darker icon and a "●" before the text; a value without a label shows "–"; the full name is in the tooltip.
- **Stats**: key figures, then the **trip in time**: one bar per run of the same phase (`Span.phases`), moving,
  idling (stopped, engine running), injection cut (hatched, takes priority over moving) and engine off (low line);
  seconds without speed or rpm stay empty. Idling runs of 30 s or more carry their length. Click = that moment on
  the Dashboard. Speed as a continuous histogram (5 km/h columns, `SPEED_STEP`; the first one, stops and creeping,
  in grey; the mean while moving dashed); time per band for rpm, pedal and boost (empty leading and trailing bands
  hidden); measurement ranges (p05–p95 box, median, clickable min and max, and the shape of the distribution: time
  per slice between min and max, `SHAPE_SLICES`, height as a square root); rpm × torque map; **g-g diagram**
  (lateral across, left on the left; longitudinal up, acceleration at the top; time per 0.02 g cell, dashed circle
  holding 95 % of the time); **driver actions**: stops after moving (5 s still at least, `STOP_MIN_S`), longest
  idling run, km between stops, clutch presses and time on the floor switch (`clutch_full`), reverse gear
  engagements (`reverse_gear`). Switch counts keep only the values 1 and 2 and start from the state just before the
  span; without the frame they show "–". With a selection: statistics of the selection only. All trips keeps the
  same frame: records instead of the trip in time, the week and the trips cloud instead of the g-g diagram and
  driver actions ([all-trips.md](all-trips.md)).
- **Diagnostics** (link icon, second click = back): samples, misses, refusals, error frames, definitions version (and
  the `redecode` command if it changed), every raw signal in its original unit, events. A trip where polling
  that worked went silent (`silenced` of the trip, `TripDatabase.silenced`: a request that had answered
  paused or removed by the board, or the board unable to send its requests for 5 s or more) lists the episodes in a
  table of its own, and carries a "⚠ polling" mark, with the signals and the times in its tooltip, beside its name in
  the header and on its row of the trip selector. The signals table sorts by a
  click on a column header (names A to Z first, figures largest first, a second click reverses; missing values stay
  last) and keeps the rows whose label, name, unit, source or status hold every word of the filter field (Esc clears
  it). Sort and filter carry over from one trip to the next.
- **Clutch**: the car only has two on/off switches. The clutch bar and card read the floor switch `clutch_full`:
  0 % released, 100 % pressed to the floor, nothing in between (title "floor switch"). `clutch_touch` is a state.

## Measurements and colours

- **One quantity = one measurement** (`MEASURES` in `domain/analysis/measure_catalog.py`): title, unit, type, number of decimals,
  `range` scale (gauges, bars, curves) and sources tried in order (e.g. intake pressure: `2401`, otherwise PID `0B`).
  A broadcast frame always comes before a polled value of the same quantity, and a quantity the bus carries is not
  polled at all: speed, engine speed, torque, pedal, coolant and ambient temperature come from the frames only (`354`
  and `186` at about 25 and 20 samples per second, `5DA`, `3B7`). The engine load is computed from the shaft and
  friction torques (`load_can`); PID `04` only serves trips that polled it without those frames. Rail pressure, air
  flow and the PID `0F` intake temperature only show on trips that polled them. A `smooth` measure (speed, engine speed, torque, power, boost and its target) is
  interpolated between two samples at most 1 s apart (`smoothAt`, `base.js`), so the needles move at the display rate;
  after the last sample the value is held.
  Pressures in bar; intake and setpoint **relative** to atmosphere, 0 at idle. Close quantities serve as last sources
  (displayed speed after wheel speed, ECU voltage after BCM battery voltage). Raw signals and refuted ones (`DIAGNOSTIC_ONLY`) only show in
  Diagnostics; an added signal must be placed in one of the two (checked by `test_dash.py`). `status:` in
  `definitions.yaml` shows a badge. `unseen` (a field of Renault's list not yet seen filled) shows on Diagnostics only,
  and goes by itself: as soon as one session, trip or stationary test, shows the signal taking two valid raw values (`VALID_RAW`, from the `valid`
  of its state measure), every page drops the badge. Cached responses carry the statuses in their key.
- **Source options**: `k` factor, then `b` offset; `valid` lists the only raw values kept (Renault two-bit switches:
  0 = unavailable, 3 = invalid), `skip` the raw values to leave aside (0x5DA coolant byte at 0xFF, 215 °C); both are
  skipped as if not received, in the statistics (`source_series`) as on
  the page (`scaledOf` returns null). A `state` measurement shows `labels[raw value]` and stays out of the statistics.
- **Brake**: raw pressure ÷ 2, capped at 100 % (`cap`); its title says the scale is provisional.
- **Power** (`power_kw`): torque × rpm / 9549, from frame 0x186, so also available listen-only. Shown in metric
  horsepower (`hp`, 66 kW = 90, `KW_TO_METRIC_HP`). It is an **ECU estimate**, not a dyno measurement. Trips recorded
  before a derived signal was added: `redecode --overwrite`.
- **One colour per measurement type** (`TYPES` in `plot.js`): speed, rpm, power, pedal, pressure, fuel, temperature,
  neutral; `data-g=<type>` sets `--c` on a block. Red is reserved for alerts. No information relies on the yellow/green
  or white/cyan pair alone.

## Themes, size, font

- **Two themes**: the system one by default, light or dark on demand (button or `T`, remembered by the browser and
  forgotten once it matches the system again; `theme.js`, loaded before the stylesheet). Tokens in `:root`
  (`--bg`, `--surface`, `--ink`… and `--c-<type>`), redefined for dark under `prefers-color-scheme` and under
  `[data-theme="dark"]` (every colour redefined: checked by `test_dash.py`). Switching theme rereads the colours
  (`readColors`) and redraws.
- **Size**: `html { font-size: clamp(13px, min(100vw / 120, 100vh / 67.5), 19px) }`, 14 px on a phone: everything is
  in `rem`, so the screen keeps its proportions from 1920 × 1080 to 2560 × 1440. **On a computer, the page itself never
  scrolls**: the view fills the remaining height and the blocks share it (Measures scrolls inside the view). On a phone
  (≤ 600 px wide), one or two columns, the speedometer above the two other pods, gauges at a fixed height, a single
  track, and every page scrolls. A phone in landscape (≤ 500 px high) gets the same
  treatment: gauges at a fixed height, every page scrolls. Between 601 and 1100 px wide, the Dashboard stacks the
  cluster, the gauges and the tracks and scrolls inside the view.
- **Touch screens**: hover styles only apply with a mouse or a pen (`@media (hover: hover)`), so a tap leaves no
  highlighted button behind. On tracks and Measures curves, a horizontal drag selects and a vertical swipe scrolls the
  page (`touch-action: pan-y`); a gesture taken over by scrolling neither selects nor moves the cursor. No text
  inflation in landscape on iOS (`-webkit-text-size-adjust`).
- **Fonts**: B612 (drawn for aircraft cockpit displays) for text, figures and canvas labels: its figures share one
  width, so live values do not jitter, and its point, comma and colon stay narrow. Embedded as woff2 (OFL licence,
  `B612.LICENSE`).

## Tooltips

Any element with `data-tip` shows its text in `#tip` after 300 ms of hover (mouse or pen, never a tap) or on keyboard
focus. The bubble sits below
the element, above it when space is short, and goes into an open dialog (top layer). It disappears on scroll, on click,
when a dialog closes and on every render.

## Computations

- Server statistics are time-weighted: each value counts for as long as it remains the last known one
  (`TripSeries.held`). `can:` frames are held until the next change, others for 30 s at most.
- Track min, median, mean, max: computed in the browser over the window's samples (`rangeStats`, `base.js`).
- Misses and refusals come from the original session: they do not exist in a `.redecode.sqlite`.
  `redecode --overwrite` replaces a `.redecode.sqlite` (never the original session).

## Checking

`tests/js/` runs the pure functions of `base.js` and `dash.js` in Node (`node --test`); `test_dash.py` checks the
structure (served scripts, pages, measurements, telltales, colours, scale, no scrolling). For the UI: headless Chrome driven over CDP (`--remote-debugging-port`), which sends real
mouse and keyboard events (`Input.dispatchMouseEvent`) and collects console errors; Firefox:
`firefox --headless --marionette`.
