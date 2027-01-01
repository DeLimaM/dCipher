# dCipher

Records the engine data of a Dacia Sandero 1.5 dCi through its OBD port, and shows it: on the head unit while driving, on
a web page afterwards. **Read-only**: [no request can write to the car](docs/architecture/read-only.md). One
exception: once per ignition, it presses the button that turns [Stop & Start](firmware/stop-start.md) off.

```mermaid
flowchart LR
    CAR(("CAN bus")) --> BOARD["«device»<br/><b>Board</b><br/>records everything"]
    BOARD -->|"USB key"| UNIT["«device»<br/><b>MediaNav</b><br/>live values"]
    BOARD -->|"Wi-Fi, hotspot"| NAS["«device»<br/><b>NAS</b><br/>cuts into trips"]
    NAS --> WEB["«device»<br/><b>Browser</b><br/>dashboard"]
```

## Documentation

| Question | Page |
|---|---|
| How does it all fit together? | [`docs/architecture.md`](docs/architecture.md) |
| What travels on the bus and between machines? | [`docs/protocols.md`](docs/protocols.md) |
| Where do I change something? | [`docs/where-to-change.md`](docs/where-to-change.md) |
| How is it tested? | [`docs/tests.md`](docs/tests.md) |

| Part | Start here | Then |
|---|---|---|
| Board | [`firmware/README.md`](firmware/README.md) | [Recorder](firmware/standalone.md), [upload](firmware/upload.md), [sleep](firmware/sleep.md), [LED](firmware/led.md) |
| Head unit | [`contract/README.md`](contract/README.md) | [USB key](firmware/components/key/README.md) |
| NAS: reception | [`docs/reception.md`](docs/reception.md) | [Cutting](docs/nas/cutting.md), [dating](docs/nas/dating.md), [decoding](docs/nas/decoding.md), [state of the board](docs/board-status.md) |
| NAS: web page | [`docs/dashboard.md`](docs/dashboard.md) | [Pages](docs/dashboard-pages.md), [measurements](docs/dashboard-measures.md), [all trips](docs/all-trips.md), [speed](docs/performance.md) |
| NAS: code | [`docs/nas/packages.md`](docs/nas/packages.md) | [Opening a trip](docs/nas/open-a-trip.md), [a request](docs/nas/http-request.md) |
| NAS: deployment | [`deploy/nas/README.md`](deploy/nas/README.md) | [Installation](deploy/nas/install.md), [access](deploy/nas/access.md) |
| Laptop | [`docs/commands.md`](docs/commands.md) | [Recording with the laptop](docs/recording.md) |

## Installation

```sh
uv sync --all-extras        # Python and tools, in the versions of uv.lock
npm ci                      # Checks of the scripts of the page, in the versions of package-lock.json
make check
```

| Extra | Brings |
|---|---|
| `logger` | python-can: the commands that reach the bus |
| `bench` | pyserial: the board over USB |
| `dev` | Tests and lint |

## Folders

| Folder | Content |
|---|---|
| `src/dcipher/` | Python: NAS and laptop, [in layers](docs/nas/packages.md) |
| `definitions.yaml` | The signals: only source for the NAS, the firmware and the head unit |
| `firmware/` | Board (ESP32-S3, ESP-IDF), and the USB key it plays |
| `contract/` | What the board gives to the program of the head unit, dTour, which has its own repository |
| `bench/`, `tools/` | Scripts of the laptop; development tools |
| `deploy/` | NAS (Docker, TrueNAS) |
| `tests/` | [Tests](docs/tests.md) |

`make deploy` updates the NAS, `make flash` the board.

## Licence

GNU GPL, version 3 or later: [`LICENSE`](LICENSE).

| Part | Comes from |
|---|---|
| Sleep of the board, its pins | [wican-fw](https://github.com/meatpiHQ/wican-fw), © 2022 Meatpi Electronics, GPL 3 or later |
| Figtree font | © 2022 The Figtree Project Authors, SIL Open Font License 1.1 |

Not affiliated with Renault, Dacia or MeatPi.
