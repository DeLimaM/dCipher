# dCipher

Reads, records and visualises engine data from a Dacia Sandero 1.5 dCi through the OBD port.
**Read-only**: allowed services are hard-coded in a whitelist, `src/dcipher/core/whitelist.py`, from which the firmware guard (`firmware/components/slcan/slcan.c`) takes its rules.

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
        USB["dcipher board"]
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
    AUTO -->|"USB: status"| USB
    AUTO -->|"Wi-Fi or hotspot: HTTP"| INGEST
    INGEST --> STORE --> DASH
    STORE -->|"nightly"| BACKUP
```

The board alone archives the whole bus and uploads it to the NAS, which cuts it into trips. The laptop is a
development tool: it records through the slcan bridge and opens its own sessions, with the same decoding code; nothing
in service depends on it ([`docs/architecture.md`, section 2](docs/architecture.md#2-the-two-paths-of-a-trip)).

Details: [`docs/architecture.md`](docs/architecture.md) for how it fits together, [`docs/protocols.md`](docs/protocols.md) for the exchanges.

## Modules

| Module               | Role                                                                                                          | May depend on      |
|----------------------|---------------------------------------------------------------------------------------------------------------|--------------------|
| `src/dcipher/core`   | signals, decoding, storage, trip format and trip folder                                                       | nothing            |
| `src/dcipher/logger` | polling and recording on the bus, simulator. **Only module that reaches the bus**                             | `core`             |
| `src/dcipher/viewer` | dashboard: computations (`analysis`, `distributions`, `timeseries`, `fuelcounter`), trip files (`tripdb`), API, UI (`web/`); laptop and NAS         | `core`, the four layers below |
| `src/dcipher/server` | NAS only: trip reception (`ingest`)                                                                           | `core`, `viewer`, the four layers below |
| `src/dcipher/board`  | laptop: board status over USB                                                                                 | `core`             |
| `src/dcipher/domain` | rules of the board status: state, alerts, next wake-up                                                         | nothing            |
| `src/dcipher/application` | actions on the board status (`SaveBoardStatus`, `ShowBoardStatus`) and the ports they need               | `domain`           |
| `src/dcipher/infrastructure` | files behind the ports                                                                                | `domain`, `application` |
| `src/dcipher/web`    | controllers and presenters of the board status                                                                | `domain`, `application`, `core/web.py` |
| `src/dcipher/cli.py` | the `dcipher` command: wires the modules together                                                             | all                |
| `firmware/`          | ESP32-S3 (ESP-IDF): slcan bridge and standalone recording                                                     | `definitions.yaml` |
| `bench/`             | system scripts: `vcan0`, `can0`, recording, transmission probe (`tx_probe.py`)                               | `logger`           |
| `deploy/`            | NAS (Docker, TrueNAS)                                                                                         |                    |

`definitions.yaml` is the source of truth for signals: read by the Python code, it also generates the firmware tables (`firmware/tools/gen_tables.py`).
Boundaries are checked by `tests/test_architecture.py`: a forbidden import makes the tests fail. Module diagram and
layering inside `core`: [`docs/architecture.md`, section 5](docs/architecture.md#5-python-modules).

## Protocols

CAN, ISO-TP, OBD-II, UDS on the bus; slcan, USB service commands and HTTP between machines; `.bin`, `.log` and
`.sqlite` files. Layers, exact formats, sequences and state machines: [`docs/protocols.md`](docs/protocols.md).

## Where to change what

| To change | Where | Also |
|---|---|---|
| A signal (formula, PID, DID, broadcast frame) | `definitions.yaml` | `firmware/tools/gen_tables.py` regenerates the firmware's fallback poll list (a test fails if it is stale); the board gets the NAS list without a flash |
| An allowed diagnostic service | `ALLOWED_SERVICES` and `LENGTH_RULES` in `src/dcipher/core/whitelist.py` | `firmware/tools/gen_tables.py` regenerates the firmware rules and test corpus, then a new firmware; read-only rule first |
| A dashboard measurement (title, unit, group, sources) | `MEASURES` in `src/dcipher/viewer/measures.py` | its type needs a colour in `style.css` and `TYPES` (`plot.js`) |
| A trip page | `PAGE_VIEWS` in `viewer/web/view.js`, its renderer (`dash.js`, `stats.js`, `diagnostics.js`), button in `index.html` | a new script goes into `SCRIPTS` (`viewer/webserver.py`) and `index.html` |
| Canvas drawing | `viewer/web/plot.js` (tracks), `cluster.js` (dials, add-on gauges), `gauges.js` (g ball, overview, engine map) | |
| Trip indicators, All trips totals | `Span`, `TripTotals`, `AllTrips` in `viewer/analysis.py`; bands and engine map in `viewer/distributions.py` | `docs/all-trips.md` |
| An HTTP route | route table of `viewer/webserver.py` (dashboard) or `server/ingest.py` (NAS); shared layer `core/web.py` | routes used by the firmware are pinned by `tests/server/test_board_contract.py` |
| Splitting into trips, dating | `core/tripcut.py`; `core/tripstore.py`, `core/tripbuild.py` | `docs/reception.md` |
| Board settings without a flash (networks, hotspot, polling off) | the NAS's `--board-config` file (`core/boardconfig.py`) | `firmware/standalone.md` |
| Firmware: CAN controller, recorder, upload, LED | `firmware/main/board_can.c` (the hardware: `board.h`), `auto_mode.c`, `auto_net.c`, the state machine (LED, sleep) in `components/tripcore/tripstate.c` | raise `PROJECT_VER` (`firmware/CMakeLists.txt`), then `firmware/publish.sh` (over the air) or `flash.sh`; `firmware/README.md` lists every file |
| Deployment | `deploy/nas/`, `make deploy` | `deploy/nas/README.md` |

## Installation

```sh
python3 -m venv .venv
.venv/bin/pip install -e '.[dev,bench,logger]'
```

Extras: `logger` (python-can, to talk to the bus), `bench` (pyserial), `dev` (tests). Without `logger`, the bus commands are missing.

## Tests and quality

```sh
make check          # lint (ruff with public docstrings, vulture, mypy), Python tests (98 % floor, lines and branches),
                    # firmware host tests (every line of the plain C components executed), simulated firmware
                    # (tests/firmware: trips through firmware/main to the NAS code), JavaScript tests
make check-fast     # while coding: lint and Python tests without coverage, stops at the first failure
make check-medianav # MediaNav programs and virtual unit (medianav/): ruff and their tests, outside `check`
```

`tests/server/test_board_contract.py` pins the HTTP routes the flashed firmware uses: they only change with a flash.
`tests/server/test_nas_use_cases.py` plays the board and the browser against both NAS services (late uploads, cut
uploads, new card, full disk, new definitions); `test_reference_trips.py` does it with real trips, copied from the NAS
by `tools/fetch_reference.sh` and skipped without them.
`tests/js/` runs the dashboard's pure functions in Node (`node --test`), the scripts loaded as the browser loads them.
`tools/screenshots.sh` captures every dashboard page (compare before and after an interface change),
`tools/display_times.py` times them in Chrome, Firefox and WebKit,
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
- `docs/dashboard.md`: dashboard (replay, pages, themes, measurements)
- `docs/all-trips.md`: All trips, totals across every trip
- `docs/reception.md`: reception on the NAS, splitting and dating, board over USB
- `docs/performance.md`: cache, rendering, how to measure
- `firmware/README.md`: slcan bridge, safety, build and flash
- `firmware/standalone.md`: standalone recorder, upload to the NAS, USB service
- `firmware/wican.md`, `firmware/sleep.md`, `firmware/led.md`, `firmware/microsd.md`: WiCAN Pro, sleep, LED, microSD archive
- `deploy/nas/README.md`: deployment on the NAS
- `medianav/README.md`: programs for the MediaNav head unit (Windows CE MIPS), linker, QEMU harness
