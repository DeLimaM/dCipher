# dCipher

Reads, records and visualises engine data from a Dacia Sandero 1.5 dCi through the OBD port.
**Read-only**: allowed services are hard-coded in a whitelist, `src/dcipher/core/whitelist.py` and `firmware/components/slcan/slcan.c`.

## Overview

```mermaid
flowchart TB
    subgraph CAR["Car"]
        BUS(("CAN bus<br/>500 kbit/s"))
    end
    subgraph BOARD["ESP32-S3 board"]
        direction LR
        BRIDGE["slcan bridge"]
        AUTO["Standalone recorder<br/>whole bus, microSD archive"]
    end
    subgraph LAPTOP["Laptop"]
        REC["dcipher record"]
        LDASH["Local dashboard"]
        SYNC["dcipher sync, board"]
    end
    subgraph NAS["NAS"]
        INGEST["ingest<br/>reception, split into trips"]
        STORE[("Trips")]
        DASH["Dashboard"]
    end
    BACKUP[("Hetzner")]

    BUS <-->|"OBD-II, UDS"| BRIDGE
    BUS -->|"listen-only"| AUTO
    BRIDGE <-->|"USB: slcan"| REC
    REC --> LDASH
    REC --> SYNC
    AUTO -->|"USB: status"| SYNC
    AUTO -->|"Wi-Fi or hotspot: HTTP"| INGEST
    SYNC <-->|"HTTP"| INGEST
    INGEST --> STORE --> DASH
    STORE -->|"nightly"| BACKUP
```

Two paths bring a trip to the NAS, both decoded by the same code:

```mermaid
sequenceDiagram
    participant B as CAN bus
    participant C as Board
    participant L as Laptop
    participant N as NAS

    rect rgba(127, 127, 127, 0.12)
    Note over B,N: A. Laptop in the car, whole bus
    B->>C: frames
    C->>L: slcan over USB
    L->>L: live decoding, .log + .sqlite
    L->>N: dcipher sync, at the end and every 15 min
    end

    rect rgba(127, 127, 127, 0.12)
    Note over B,N: B. Board alone, whole bus
    B->>C: every frame, into the archive (microSD)
    C->>N: PUT /api/archive, oldest first, known Wi-Fi or phone hotspot
    N->>N: split into trips, decoding, .bin + .log + .sqlite
    N-->>C: hash confirmed, the board frees the sectors
    end
```

Details: [`docs/architecture.md`](docs/architecture.md) for how it fits together, [`docs/protocols.md`](docs/protocols.md) for the exchanges.

## Modules

| Module               | Role                                                                                                          | May depend on      |
|----------------------|---------------------------------------------------------------------------------------------------------------|--------------------|
| `src/dcipher/core`   | signals, decoding, storage, trip format and trip folder                                                       | nothing            |
| `src/dcipher/logger` | polling and recording on the bus, simulator. **Only module that reaches the bus**                             | `core`             |
| `src/dcipher/viewer` | dashboard: computations (`analysis`, `distributions`, `timeseries`), API, UI (`web/`); laptop and NAS         | `core`             |
| `src/dcipher/server` | NAS only: trip reception (`ingest`)                                                                           | `core`, `viewer`   |
| `src/dcipher/sync`   | laptop: sync with the NAS, board status over USB                                                              | `core`             |
| `src/dcipher/cli.py` | the `dcipher` command: wires the modules together                                                             | all                |
| `firmware/`          | ESP32-S3 (ESP-IDF): slcan bridge and standalone recording                                                     | `definitions.yaml` |
| `bench/`             | system scripts: `vcan0`, `can0`, recording, transmission probe (`tx_probe.py`)                               | `logger`           |
| `deploy/`            | NAS (Docker, TrueNAS), laptop (systemd)                                                                       |                    |

```mermaid
flowchart TB
    CLI["cli.py"]
    LOGGER["logger<br/>only one to reach the bus"]
    SERVER["server<br/>NAS"]
    SYNC["sync<br/>laptop"]
    VIEWER["viewer<br/>laptop and NAS"]
    CORE["core<br/>bus-free base"]
    DEFS[("definitions.yaml")]
    FW["firmware"]

    CLI --> LOGGER
    CLI --> SERVER
    CLI --> SYNC
    CLI --> VIEWER
    LOGGER --> CORE
    SERVER --> VIEWER
    SERVER --> CORE
    SYNC --> CORE
    VIEWER --> CORE
    DEFS --> CORE
    DEFS -->|"generated tables"| FW
```

`definitions.yaml` is the source of truth for signals: read by the Python code, it also generates the firmware tables (`firmware/tools/gen_tables.py`).
Boundaries are checked by `tests/test_architecture.py`: a forbidden import makes the tests fail.

## Protocols

```mermaid
flowchart TB
    subgraph BUS["On the bus"]
        SIG["Signals: formulas from definitions.yaml"]
        OBD["OBD-II: modes 01, 03, 09"]
        UDS["UDS: services 19, 22"]
        ISO["ISO-TP"]
        CAN["CAN 500 kbit/s, 11-bit"]
        BC["Broadcast frames"]
        SIG --> OBD --> ISO --> CAN
        SIG --> UDS --> ISO
        SIG --> BC --> CAN
    end
    subgraph LINKS["Between machines"]
        SL["slcan: text over USB or TCP"]
        XS["X commands: USB service"]
        ING["HTTP + token: trips, sync"]
        API["HTTP, gzip, ETag, SSE: dashboard"]
    end
    subgraph FILES["Files"]
        BIN[".bin: binary trip"]
        LOG[".log: candump format"]
        SQL[".sqlite: measurements, WAL"]
    end
    CAN -.-> SL
    SL -.-> LOG
    XS -.-> BIN
    ING -.-> BIN
    LOG -.-> SQL
    SQL -.-> API
```

Exact formats, sequences and state machines: [`docs/protocols.md`](docs/protocols.md).

## Installation

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[dev,bench,logger]'
```

Extras: `logger` (python-can, to talk to the bus), `bench` (pyserial), `dev` (tests). Without `logger`, the bus commands are missing.

## Tests and quality

```sh
make check          # lint, Python tests (coverage floor in pyproject.toml), firmware host tests, JavaScript tests
make check-fast     # while coding: lint and Python tests without coverage, stops at the first failure
```

`tests/server/test_board_contract.py` pins the HTTP routes the flashed firmware uses: they only change with a flash.
`tools/screenshots.sh` captures every dashboard page (compare before and after an interface change),
`tools/bench.sh` measures redecoding and the dashboard endpoints.

## Deployment

```sh
make deploy             # NAS: checks, copy, restart, health check of both services, automatic rollback
make deploy-rollback    # NAS: back to the previous code
make flash              # WiCAN Pro over USB (firmware/wican.md)
```

The laptop runs the working tree directly (`pip install -e`): nothing to deploy. Details: `deploy/nas/README.md`.

## Documentation

- `docs/architecture.md`: stack diagrams: machines, NAS, network, modules, firmware
- `docs/protocols.md`: protocol diagrams: CAN, ISO-TP, OBD, UDS, slcan, formats, API
- `docs/application.md`: commands, recording, limits
- `docs/dashboard.md`: dashboard (live, replay, pages, themes, measurements)
- `docs/all-trips.md`: All trips, totals across every trip
- `docs/sync.md`: NAS sync, board over USB, reception
- `docs/performance.md`: cache, rendering, how to measure
- `firmware/README.md`: slcan bridge, safety, build and flash
- `firmware/standalone.md`: standalone recorder, upload to the NAS, USB service
- `firmware/wican.md`, `firmware/sleep.md`, `firmware/led.md`, `firmware/microsd.md`: WiCAN Pro, sleep, LED, microSD archive
- `deploy/nas/README.md`: deployment on the NAS
