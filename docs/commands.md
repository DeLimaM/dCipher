# The `dcipher` command

```mermaid
flowchart LR
    CLI["«module»<br/>cli.py"] --> LC["«module»<br/>logger/commands.py"]
    CLI --> CC["«module»<br/>composition/commands.py"]
    CLI --> BC["«module»<br/>board/commands.py"]
    LC --> L["record, identify, sim,<br/>dids, dids-compare"]
    CC --> C["ingest, dash, redecode,<br/>screenlog"]
    BC --> B["board status, sd, sd-check"]
```

| Command | Effect |
|---|---|
| `record` | [Records](recording.md) a session: `--iface`, `--duration`, `--listen-only`, `--no-uds` |
| `identify` | Identification only: VIN, supported PIDs, UDS `F180` to `F19F` |
| `sim` | Simulated engine computer, on `vcan` only |
| `dids` | Inventory of the identifiers the engine computer advertises |
| `dids-compare` | Compares it with a database, without extracting it |
| `dash` | [Dashboard](dashboard.md) at `http://127.0.0.1:8765/` |
| `redecode` | Decodes a `.log` again with the present definitions |
| `screenlog` | What the program on the head unit wrote in its log during a trip (`.bin`), and how the head unit used the key |
| `ingest` | [Reception](reception.md) on the NAS |
| `board` | Board on the laptop's USB, below |

- Without python-can, as on the NAS, the bus commands are missing and the rest works.
- `record`, `identify` and `dids` transmit on a real bus only with `--transmit-on-real-bus`.
- Sessions go to `~/.local/share/voiture-ecu/sessions/`, `--out` to change it.

## Trying without the car

```sh
bench/vcan.sh                                      # virtual interface vcan0
.venv/bin/dcipher sim --iface vcan0                # terminal 1
.venv/bin/dcipher record --iface vcan0 --duration 60   # terminal 2
.venv/bin/dcipher dash
```

Replaying a capture: `record --listen-only --iface vcan0`, then `canplayer -I <session>.log vcan0=can0`.

## Board plugged in over USB (`dcipher board`)

Needs the [bridge](../firmware/bridge.md), CAN channel closed. Trips do not go over USB.

| Command | Says |
|---|---|
| `board status` | Firmware, polling list, storage, sectors waiting; exit code 1 if nothing is kept |
| `board sd` | State of the microSD |
| `board sd-check --erase` | [Checks its real capacity](../firmware/microsd.md#putting-a-card-in), erases the archive |

## Dashboard on another address

`--host`, then `--allowed-host` for the names accepted and `--allow-from` for the client networks.
