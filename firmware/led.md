# Status LED

The colour shows where the data stands, the rhythm what the board does. The NAS receives the same state as `phase`.

```mermaid
stateDiagram-v2
    state "Green flash: all on the NAS" as Green
    state "Solid: capture" as Capture
    state "Magenta flash: data waiting" as Magenta
    state "Magenta 5 Hz: sending" as Sending
    state "Red flash: last connection failed" as Failed
    [*] --> Green
    Green --> Capture: bus talks
    Capture --> Magenta: bus silent
    Magenta --> Sending: NAS reached
    Magenta --> Failed: network, tunnel or NAS failed
    Failed --> Sending: NAS reached
    Sending --> Green: everything sent
```

| LED | State | `phase` |
|---|---|---|
| Off | Asleep, no power, or the first seconds of boot | `sleep` |
| Solid blue | Bridge, asked by the laptop | `bridge` |
| Solid red | Archive unavailable: nothing is recorded | `fault` |
| White, 1 Hz | Update in progress, until the restart | `updating` |
| Magenta, 5 Hz | Sending to the NAS | `sending` |
| Solid green or magenta | Capture; magenta: data waiting for the NAS | `capture` |
| Red flash every 2 s | Data waiting, last connection failed | `send_failed` |
| Green or magenta flash every 2 s | Awake, no capture | `scheduled`, `idle` |

The first line that applies wins, from top to bottom; a capture hides an update. Green also shows when no network is
configured.

**Colours to tell apart**: no yellow nor cyan, too close to green and white behind the diffuser. White always blinks;
blue only comes when the laptop asked for it.

Code: `tst_state` and `tst_led` (`components/tripcore/tripstate.c`), task in `main/machine.c`, `board_led_rgb` in
`main/board.c`.
