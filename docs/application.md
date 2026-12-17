# dCipher: commands, recording

Module overview, installation, tests: `README.md` at the root. Diagrams: [`architecture.md`](architecture.md), [`protocols.md`](protocols.md). ISO-TP transport: the `can-isotp` kernel module
(native Python socket, no library).

## Recording

```
poller ──(IsoTpClient.request: whitelist)──► kernel ISO-TP socket ──► bus
                                                                       │
recorder ◄── raw CAN socket (python-can) ◄─────────────────────────────┘
   ├─ raw layer     : <session>.log  (candump -l format, replayable with canplayer)
   └─ passive ISO-TP → decoder → <session>.sqlite
```

Decoding is done **by listening to the bus**, not from the poller's
responses: the same path (`FrameRecorder`) serves recording, listen-only, `redecode` and the board's trips.

| File | Role |
|---|---|
| `domain/signals/whitelist.py` | Allowed services 0x01, 0x03, 0x09, 0x19, 0x22; IDs 0x7DF, 0x7E0–0x7E7 |
| `definitions.yaml`, read by `infrastructure/definitions/` | Signals, formulas, periods, versioned |
| `domain/signals/formula.py` | Safe formula evaluation (AST, no `eval`) |
| `domain/signals/decoder.py` | Responses → samples (+ derived: boost, L/100 km) and events (VIN, supported PIDs, faults, refusals) |
| `domain/signals/passive_iso_tp.py` | ISO-TP reassembly from raw frames |
| `infrastructure/sessions/frame_recorder.py` | Frame → raw layer and decoded layer, without bus access |
| `infrastructure/sessions/raw_log.py`, `session_db.py` | candump file; SQLite (tables `session`, `signal`, `sample`, `event`, WAL) |
| `domain/signals/identification.py` | ISO 14229 F180–F19F names, text/hex rendering, identification sheet |
| `infrastructure/tripformat/` | Board trip format |
| `logger/transport.py` | `IsoTpClient.request` = the only transmit path; handles NRC 0x78 |
| `logger/poller.py` | Identification (VIN, PID masks) then loop; ≥ `min_interval` between requests; counts misses |
| `logger/recorder.py` | Plugs `FrameRecorder` into python-can |
| `logger/dids.py` | Inventory of advertised DIDs (read-only), comparison with a database without extraction |
| `logger/sim.py` | Simulated ECU; refuses any interface other than vcan |
| `web/dashboard/`, `domain/analysis/` | Dashboard: replay, statistics for one trip or all of them. Read-only, no library |

## Commands

```sh
L=.venv/bin/dcipher
$L sim --iface vcan0                            # terminal 1: simulated ECU
$L record --iface vcan0 --duration 60           # terminal 2: session
$L record --iface can0 --listen-only            # transmits nothing
$L identify --iface can0 --transmit-on-real-bus # identification sheet only
$L record --iface can0 --transmit-on-real-bus   # polling on the real bus: started by hand
$L redecode <session>.log                       # new decoded layer from the raw one
$L dash                                         # dashboard: http://127.0.0.1:8765/
$L dids --iface can0 --transmit-on-real-bus     # inventory: DID masks and 4 identifiers
$L dids-compare <x>.dids.json <base>.zip        # compare with files of the same software
                                                # --top N: closest files listed (12 by default)
```

- Identification (start of `record`, or `identify` alone): mode 09 (VIN,
  CALID, name), PID masks, then UDS 0x22 F180–F19F (32 requests,
  ≥ `min_interval` between each). The sweep stops on NRC 0x11 (service not
  supported) or 3 silences in a row. `--no-uds` to skip it.
- Sessions in `~/.local/share/voiture-ecu/sessions/` (outside Nextcloud),
  `--out` to change it.
- `record` refuses to transmit on a non-vcan interface without
  `--transmit-on-real-bus` (type read with `ip -d -j link`).
- Replaying a capture: `dcipher record --listen-only` on one side,
  `canplayer -I <session>.log vcan0=can0` (or `vcan0=vcan0`) on the other.

## Tests

`test_vcan_integration.py` (simulator + logger + redecode on the real kernel, vcan0 + can-isotp) is skipped when vcan0 is
missing. `tests/tooling/` covers the bench scripts with stubs and a simulated bridge.

## Known limits

- Single-PID requests (the decoder already reads multi-PID responses).
- Broadcast frames: all recorded raw; only those in the
  `broadcast` section of `definitions.yaml` are decoded (eco mode, pedal, fuel counter,
  trip computer, accelerations, and the fields taken from Renault's CAN-V list).
- No recovery after the bridge disconnects.

## Dashboard (`dcipher dash`)

Replay, pages, themes, measurements: [`dashboard.md`](dashboard.md).

## Board plugged in over USB (`dcipher board`)

Board plugged into the laptop, CAN channel closed (no recording running). Port found automatically (`--port`
otherwise). `board/usb.py` talks to the firmware's `X` service commands (`../firmware/standalone.md`). Captures do not go
over USB: they go to the NAS over the network.

| Command | Effect |
|---|---|
| `dcipher board status` | Firmware, polling list version, archive storage (microSD or internal memory), sectors waiting for the NAS, overwritten, write errors; exit code 1 if nothing is kept |
| `dcipher board sd`, `sd-check --erase` | WiCAN Pro microSD (`../firmware/microsd.md`) |

## Listen-only fallback, access to the dashboard

Listen-only, PIDs are missing: speed, engine speed, torque, pedal, coolant and ambient temperature come from the
broadcast frames in every mode (no PID duplicates them), and so do the engine load and the injected quantity, computed
from the torques and the fuel counter; only the polled quantities (boost and its target, barometric pressure, soot)
stay empty.
Dashboard on another address: `--allowed-host` restricts the accepted names (`Host` header), `--allow-from` the
client networks (source address); on a non-writable folder, databases are
opened with `immutable=1`.

## Reception on the NAS

`dcipher ingest`: [`reception.md`](reception.md). "Board" button: [`board-status.md`](board-status.md).
