# Measurements of the dashboard

One quantity = one `Measure` of `domain/analysis/measure_catalog.py`, with its sources tried in order.

```mermaid
%% uml classes LR: Measure MeasureSource
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class Measure {
        +id: str
        +title: str
        +kind: str
        +unit: str
        +digits: int
        +group: str
        +short: str | None
        +counter: bool
        +ref: str | None
        +scale: tuple[float, float] | None
        +clip: bool
        +cap: float | None
        +smooth: bool
        +steady: bool
        +warn: float | None
        +crit: float | None
        +low: float | None
        +state: bool
        +labels: dict[int, str] | None
        +on: tuple[int, ...] | None
        +of(group, ident, title, kind, unit, digits, signal, factor, offset, counter, scale, skip) Measure$
        +state_of(ident, title, signal, labels, on) Measure$
        +scaled(source, value) float
        +to_json() dict[str, object]
    }
    class MeasureSource {
        +signal: str
        +factor: float
        +offset: float
        +valid: tuple[int, ...] | None
        +skip: tuple[float, ...]
        +rest: float | None
        +to_json() dict[str, object]
    }
    Measure --> "*" MeasureSource : +sources
```

| Attribute | Meaning |
|---|---|
| `sources` | First signal present in the trip wins: a broadcast frame before a polled value |
| `factor`, `offset` | raw × factor + offset |
| `valid`, `skip` | Only raw values kept; raw values left out (as if not received) |
| `rest` | Raw values up to this one read as 0: the brake pressure flickers between its two lowest steps with the foot off |
| `smooth` | Interpolated between two samples at most 1 s apart: gauges move at the display rate |
| `steady` | Accelerations: counted in the statistics as the ball shows them, the mean of half a second on both sides (`counted`): a pothole is no record |
| `state`, `labels` | Shown as a text, never in the statistics |
| `cap` | Highest value shown |
| `scale`, `clip`, `warn`, `crit`, `low` | Scale of the ranges, cut at its top or not; thresholds |
| `counter`, `ref` | Shown by its change over the trip; setpoint shown with the measure |

## Where the values come from

| Quantity | Source |
|---|---|
| Speed, engine speed, torque, pedal, coolant, outside temperature | Frames only: `354`, `186`, `5DA`, `3B7` |
| Engine load | Shaft and friction torques (`load_can`); PID `04` in older trips |
| Boost and setpoint | Relative to atmosphere, 0 at idle: `2401`, otherwise PID `0B` |
| Fuel flow, instant consumption | Fuel counter `66A` over 2 s (`CounterFlow`), none below 5 km/h; polled quantities without it |
| Injected quantity | ECU reading, otherwise the counter over the mean engine speed (rpm / 30 injections a second, 0.83 kg/L), none below 300 rpm |
| Power (`power_kw`) | Torque × rpm / 9549: an **ECU estimate**, in metric horsepower (66 kW = 90) |
| Brake | Raw pressure ÷ 2, capped at 100 %: provisional scale; 0 % up to 0.5 bar |
| Yaw rate | `12E`, moved by what the sensor reads with the car stopped, −0.2238 °/s |
| Rail pressure, air flow, intake temperature | Only trips that polled them |

A signal added to the definitions appears in the trips already recorded too: their files are
[made again](nas/open-a-trip.md#after-a-change-of-code-or-definitions).

## Statistics

- Weighted by time: a value counts as long as it stays the last known one (`TripSeries`); a frame until the next
  change, others 30 s at most.
- Lowest, median, average and highest of a track are computed in the browser with the same rules (`rangeStats`,
  `values.js`), from the samples as recorded, those of the accelerations too. Both sides are tested on the same examples:
  `tests/shared/measures.json`.

## Status badges

`status:` in `definitions.yaml` shows a badge. `unseen` (never seen filled) shows on Diagnostics only, and goes by
itself once a trip shows two valid values. Refuted and raw signals (`DIAGNOSTIC_ONLY`) only show in Diagnostics; every
signal must be placed in one of the two, a test checks it.

## Colours

One colour per type (`TYPES`, `plot.js`): speed, rpm, power, pedal, pressure, fuel, temperature, neutral. The
colours of what is wrong (`--bad`, `--warn`) always come with a name or a sign. **No information rests on yellow against green, or white against cyan, alone.**
