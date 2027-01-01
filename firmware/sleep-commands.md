# Sleep: commands and report

What the board reports about its [sleep](sleep.md), on the USB and to the NAS.

```mermaid
sequenceDiagram
    participant L as Laptop
    participant B as Board
    participant N as NAS
    Note over B: a sleep ends: report kept<br/>in RTC memory, restart
    L->>B: XV
    B-->>L: state, report of the sleep
    B->>N: POST /api/device (sleep, wakes)
    N-->>B: wakes_ack
    Note over B: acknowledged wake-ups dropped
```

A power cut loses the report and the wake-up log. The log holds 24 boots: those without a network wait for the next
contact with the NAS.

## Commands (channel closed)

| Command | Effect |
|---|---|
| `XV` | `XV <mV> <state>`, then the report of the previous sleep |
| `XS` | Sleep right away, even with a host on the USB (tests). The USB drops; bus traffic wakes the board at once |
| `XO` | Probe of the [OBD chip](obd-chip.md), about 10 s, nothing sent on CAN |

After `XS`, the USB may re-enumerate several times on the laptop.

## Fields of the report

| `XV` | Status `sleep` | Meaning |
|---|---|---|
| `enter`, `wake` | `enter_mv`, `wake_mv` | Battery when falling asleep, then at the last reading |
| `naps` | `naps` | 2 s naps |
| `forced` | `forced` | Sleep asked by `XS` |
| `reason` | `reason` | 1 voltage, 2 bus, 3 scheduled, 0 none |
| `bus` | `bus_armed` | Wake-up on the bus armed |
| `rxd-low` | `rxd_low` | RXD already low in standby: the bus was back |
| `guard` | `guard` | Sleep from the battery guard |
| `idle` | `idle` | Bus wake-ups in a row without a frame |
| `obd` | | Chip at the last check: 1 asleep, 0 awake, 2 given up |
| `asleep-ms` | | Time the chip took to fall asleep, -1 if it did not |
| `resleeps`, `woke-nap` | | Times the chip was put back to sleep, first nap it was found awake |

The wake-up log adds the lowest voltage, `slept` and whether the battery held back the scheduled wake-up
(`components/tripcore/include/tripwake.h`).
