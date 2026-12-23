# Bridge: the laptop on the bus

One boot at a time, on the laptop's request: the board becomes a [slcan](../docs/protocols/slcan.md) adapter, seen as
`/dev/ttyACMn`, then `can0`. Code: `main/main.c`. How it is entered and left:
[`standalone.md`](standalone.md#bridge-or-recorder).

```mermaid
flowchart TB
    TWAI["«device»<br/>TWAI controller"] -->|"interrupt"| Q["Receive queue<br/>256 frames"]
    Q --> BT["«task» bus<br/>core 1, priority 6"]
    BT -->|"slcan text, in blocks"| USB["«device»<br/>USB-Serial-JTAG"]
    USB -->|"FIFO read directly"| HT["«task» host<br/>core 0, priority 5"]
    HT -->|"frame to send"| GUARD["slcan_tx_allowed"]
    GUARD -->|"allowed: pool of 8 frames"| TWAI
    HT -->|"X lines, channel closed"| SVC["usb_service.c"]
```

| Difference from Lawicel | Reason |
|---|---|
| Only `S6` (500 kbit/s) | The only speed of the car's bus |
| `C` accepted at any time | The kernel sends it on open |
| `z` or BELL after a transmission | Accepted, or refused by the [guard](can-bus.md#read-only-guard) |
| [`X…` commands](../docs/protocols/usb-service.md) | Status and tests, channel closed |

The bridge archives nothing: the laptop records.

## No command lost

| Direction | How |
|---|---|
| Laptop to board | The ESP-IDF driver drops a packet when its buffer is full. Its receive interrupt is off: `host_task` reads the FIFO, and a full FIFO makes the laptop wait |
| Board to bus | Pool full: waits up to 20 ms, because the kernel ignores a BELL |
