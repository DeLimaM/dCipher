# Firmware: code map

```mermaid
flowchart LR
    MAIN["«component»<br/>main/: application"] -. «use» .-> CORE["«component»<br/>components/<br/>plain C"]
    MAIN -. «use» .-> HW["«component»<br/>main/board*.c<br/>hardware layer"]
    KEY["«component»<br/>components/key"] -. «use» .-> CORE
    MAIN -. «use» .-> KEY
    HW -. «use» .-> IDF["«component»<br/>ESP-IDF, MicroLink"]
    GEN["tools/gen_tables.py"] -->|"generated headers"| CORE
```

## `main/`: the application

| File | Role |
|---|---|
| `main.c` | Choice at boot; the two tasks of the [bridge](bridge.md) |
| `auto_mode.c` | [Recorder](standalone.md) task; state shared with the network in `auto_mode_internal.h` |
| `auto_net.c` | Network task: scan, session with the NAS, [upload](upload.md) |
| `auto_config.c`, `nas_config.c` | [Settings](settings.md): provisioned, received from the NAS |
| `poll_plan.c` | [Polling list](polling.md) received from the NAS |
| `archive.c` | [Archive](microsd.md) task: microSD, otherwise internal memory |
| `medianav_key.c` | The [MediaNav key](components/key/README.md) on the native USB; the laptop's request for the bridge |
| `machine.c` | State of the board, [LED](led.md) task |
| `sleep_mode.c`, `wake_log.c` | [Sleep](sleep.md), log of the wake-ups |
| `ota.c` | [Updates over the air](updates.md) |
| `usb_service.c` | Service commands `X…` of the bridge |
| `cpu_load.c`, `reset_info.c` | Load of the two cores; why the board booted |

## `main/`: the hardware layer

`board.h` is its interface, `board_pins.h` its pins.

| File | Hardware |
|---|---|
| `board.c` | Transceiver standby, LED, OBD chip, battery voltage, [USB switch](usb-switch.md) |
| `board_can.c` | [CAN controller](can-bus.md): open, close, transmit, errors |
| `board_settings.c`, `board_storage.c` | Settings memory (NVS); microSD and archive partition |
| `board_net.c`, `board_tunnel.c` | Wi-Fi and HTTP; [Tailscale tunnel](tunnel.md) |
| `board_ota.c`, `board_usb.c` | Application slots; native USB as the bridge's serial port |
| `board_sys.c`, `board_cpu.c` | Clock, restart, crash record, memory, light sleep; CPU load |

## `components/`: plain C, no ESP-IDF

| Component | Role |
|---|---|
| `slcan` | slcan protocol and read-only guard |
| `stopstart` | [Stop & Start off by default](stop-start.md): when to press, its guard |
| `buslink` | Packets of raw bus for the MediaNav key: sender and receiver |
| `livecore` | Decoding for the MediaNav dashboard, same results as the NAS decoder; run by the key |
| `tripcore` | The board's decisions, one file per subject, below |

`components/key`, the [MediaNav key](components/key/README.md), is plain C in its `core/` only.

| `tripcore/` | Decides |
|---|---|
| `tripcore.c` | Start and end of a capture, trip format, polling |
| `tripstate.c`, `tripsleep.c`, `tripwake.c` | State and LED; sleep and wake-up; wake-up log |
| `tripnet.c`, `tripconf.c`, `tripota.c` | When to connect, to which network; settings; which image to install |
| `tcarchive.c` | Sector ring of the archive |
| `tripusb.c` | Key or bridge on the USB |
| `tripheap.c`, `tripcpu.c` | Memory and load reports |

## Tools

| File | Role |
|---|---|
| `idf.sh`, `sign.sh`, `flash.sh`, `publish.sh` | [Build, sign, flash, publish](build.md) |
| `sdkconfig.defaults`, `partitions.csv` | ESP-IDF configuration; flash layout |
| `tools/gen_tables.py` | Generated headers: whitelist, its test corpus, fallback polling list, decoding table of the key; `contract/values.json` |
| `tools/provision.py` | Writes the [settings](settings.md) |
| `tools/usb_bridge.py`, `tools/wican_rescue.py` | Asks for the bridge; [flashes a board that no longer answers](wican.md) |
| `tools/fetch_tailnet.py` | Downloads and patches the [Tailscale components](tunnel.md) |
| `tools/function_diff.py` | What differs between two builds, function by function |
| `tools/sim_coverage.py` | Share of `main/` run by the [simulation](test/sim/README.md) |
| `test/host/`, `test/sim/` | Tests of the plain C; the whole firmware simulated |
