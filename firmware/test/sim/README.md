# Simulated firmware

`firmware/main` and the MediaNav key, **unchanged**, run on the laptop: a test replays the car's bus and the real NAS
code receives the trip.

```mermaid
flowchart LR
    TEST["«component»<br/>tests/firmware<br/>pytest"] -->|"replay file, options"| BOOT
    subgraph BOOT["«process» one boot: sim_trip.c"]
        direction TB
        FW["«component»<br/>firmware/main, components/key"]
        FAKE["«component»<br/>simulated ESP-IDF, FreeRTOS,<br/>TinyUSB, hardware"]
        FW --> FAKE
    end
    BOOT -->|"HTTP on loopback"| NAS["«component»<br/>reception service"]
    BOOT <-->|"what outlives a restart"| STATE[("state folder")]
```

One process is one boot. Exit code 70 is a restart, 71 a power cut: the test then starts the program again with the
same state folder. Same input, same bytes.

| File | Stands for |
|---|---|
| `sim_kernel.c` | FreeRTOS: one task at a time, virtual time that jumps to the next event |
| `sim_idf.c` | Memory, clock, NVS, microSD, internal flash |
| `sim_boot.c` | Restarts, RTC memory, bootloader and rollback, light sleep, battery, power cuts |
| `sim_net.c` | Wi-Fi, tunnel, HTTP, and their faults |
| `sim_bus.c` | CAN controller and the car's bus; an engine computer that answers and holds the Stop & Start state, on request |
| `sim_usb.c` | Head unit or laptop on the USB |
| `sim_fakes.c` | `board.c` and `board_cpu.c`, the only files of `main/` replaced |
| `idf/` | The headers the firmware includes |
| `sim_trip.c` | The program; every option in the comment at its top |

What the tests play: [`scenarios.md`](scenarios.md).

## Running

```sh
make -C firmware/test/sim test             # simulated kernel alone
.venv/bin/python -m pytest tests/firmware  # the scenarios (in `make check`)
make -C firmware/test/sim coverage         # share of main/ they run, file by file
```

Each copy of the repository builds in its own folder of `~/.cache/voiture-ecu/firmware-sim/`. Everything runs under
ASan and UBSan.

## What it cannot show

| Not simulated | Consequence |
|---|---|
| Time taken by the code | No starved task, no late write, unless a test stalls a task |
| Two cores at once | Races between them |
| Radio, real tunnel, power use, USB timing | Only decisions are checked |
| `board.c` | The transceiver, the OBD chip and the battery are scripted |
| Image signature | A marker stands for it |
