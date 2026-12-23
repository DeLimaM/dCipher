# Sleep

The CAN bus decides when the board sleeps and wakes, not the battery voltage: the engine computer can hold the battery
at about 12 V with the engine running.

```mermaid
stateDiagram-v2
    state "Awake, bus talking" as normal
    state "Awake, bus silent" as quiet
    state "Asleep" as sleeping
    state "Asleep, voltage back" as pending
    [*] --> normal: boot
    normal --> quiet: no frame, no host
    quiet --> normal: frame or host
    normal --> sleeping: battery guard, XS
    quiet --> sleeping: silent long enough
    sleeping --> pending: 13.2 V or more
    pending --> sleeping: below 13.2 V
    sleeping --> [*]: bus traffic, or 6 h
    pending --> [*]: after 1 s
```

Every wake-up is a restart. Awake, the board reads the bus and the battery every 3 s; asleep, it naps 2 s at a time.

## Reasons to sleep

Checked in this order, `slept` being the name in the wake-up log:

| `slept` | When |
|---|---|
| `forced` | `XS` command |
| `battery_guard` | Below 11.5 V for 5 min, even with the bus talking or a host on the USB |
| `scheduled_done` | Scheduled wake-up, bus silent since boot, no host: network pass over, nothing held for the NAS |
| `bus_silent` | Bus silent for 5 min, no host on the USB, nothing held for the NAS |

A host is the head unit reading the MediaNav key, or the computer using the bridge.
The bus outlives the engine by a few minutes: the board sleeps about 10 min after the engine stops.

## Reasons to wake

| `reset` | When | Not when |
|---|---|---|
| `sleep_bus` | Any traffic: the transceiver, in standby, pulls RXD low | After the battery guard, or two bus wake-ups in a row without a frame |
| `sleep_scheduled` | 6 h asleep, to fetch an update and send what is left | After the battery guard, or below 12.2 V |
| `sleep` | 13.2 V or more for 1 s: fallback | Voltage never seen below 13.2 V during this sleep (charger) |

The bus wakes up with the ignition, before the engine starts: the capture holds the starter.

## Work held for the NAS

| Moment | Sleep waits while |
|---|---|
| During a session | archive sectors are left, or a firmware image waits |
| Between two sessions | archive sectors are left, and a known network was found since the last capture (or since boot) |
| At most | 15 min of silent bus in all; what is left goes at the next wake-up |

A network found, then lost, keeps the board awake up to that limit, with an attempt every 2 min.

## Falling asleep, step by step

```mermaid
sequenceDiagram
    participant S as sleep_mode.c
    participant A as auto_mode.c
    participant B as board layer
    S->>A: auto_mode_park()
    Note over A: capture written, CAN closed,<br/>upload given 60 s, Wi-Fi off,<br/>key off the USB
    S->>B: board_transceiver(false)
    S->>B: board_led_rgb(0, 0, 0)
    S->>B: board_obd_chip_sleep()
    S->>B: board_can_wake_arm(armed)
    loop until a reason to wake
        S->>B: board_nap(2 s)
        B-->>S: bus activity
        S->>B: board_battery_mv()
        S->>B: board_obd_chip_asleep()
    end
    S->>B: board_restart()
```

In bridge mode, `bridge_park()` (`main.c`) replaces `auto_mode_park()`: tasks stopped, CAN closed.

## See also

| Subject | Where |
|---|---|
| Commands `XV`, `XS`, `XO`, and the report of a sleep | [`sleep-commands.md`](sleep-commands.md) |
| OBD chip: status pin, falling asleep, retries | [`obd-chip.md`](obd-chip.md) |
| Decision awake: `tst_step` | `components/tripcore/tripstate.c` |
| Decision asleep, every delay and threshold | `components/tripcore/tripsleep.c`, `include/tripsleep.h` |

Hardware side ported from wican-fw **v4.52p** (© 2022 Meatpi Electronics, **GPL-3.0**): `main/sleep_mode.c` and
`components/tripcore/tripsleep.c` derive from it. There, the voltage decides instead of the bus.
