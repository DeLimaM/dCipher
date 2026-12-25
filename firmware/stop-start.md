# Stop & Start off by default

The car turns Stop & Start on at each ignition. The recorder presses the dashboard button once, in the driver's place;
the button then works as usual. Code: `components/stopstart/`, called by `main/auto_mode.c`.

```mermaid
stateDiagram-v2
    state "Waiting for an ignition" as Wait
    state "Armed" as Armed
    state "Left to the driver" as Driver
    [*] --> Wait
    Wait --> Armed: ignition seen coming on
    Armed --> Driver: button pressed by the driver
    Armed --> Driver: engine running for 12 s, function on, one press
    Driver --> Armed: ignition off
```

| Frame, every 100 ms | From | Read |
|---|---|---|
| `350` byte 0, bits 3-0 | Body computer | Vehicle state: 4 or less, ignition off; 7, engine running; 8 and 9, automatic restart and stop |
| `4AC` byte 3, bits 5-4 | Body computer | Button: 1 pressed, 2 released |
| `41A` byte 0, bit 2 | Engine computer | 1: function off (lamp of the button) |
| `41D` byte 0, bits 1-0 | Engine computer | 1: function available; 2: not |

## The press

The button is a toggle: a press too many would turn the function back on. Hence:

| Rule | Why |
|---|---|
| Only if `41A` says "on" and `41D` "available", both under 500 ms old | Never a press that turns it on |
| Only if the board saw the ignition come on | Woken up on the road, it does not know what the driver chose |
| Never after a press of the driver's; an automatic stop or a stall is the same cycle | The driver decides |
| One press per cycle, even without effect | No insisting on the bus |
| A copy of the last `4AC`, 40 to 60 ms after it | The body computer keeps sending its own: the two never meet |

Same conditions as [polling](polling.md): engine running, no error on the bus, `POLL=1`. `STOPSTART=0` in the
[NAS settings](settings.md) turns it off from the next boot on. Its guard:
[`docs/architecture/read-only.md`](../docs/architecture/read-only.md#the-one-exception).

Each press, then its result, is an event `stop_start` of the [trip](../docs/protocols/trip-format.md).
