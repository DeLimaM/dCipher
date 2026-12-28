# Simulated firmware: scenarios

In `tests/firmware/`, helpers in `simrun.py`.

```mermaid
sequenceDiagram
    participant T as Test
    participant B as Simulated board
    participant N as Reception service
    T->>N: starts it on a free port
    T->>B: first boot: replay file, networks, faults
    B->>N: upload
    B-->>T: 70, restart
    T->>B: next boot, same state folder
    B-->>T: 0, asleep for good
    T->>N: trips published
    Note over T: every frame, in order, at its time
```

| File | Plays |
|---|---|
| `test_sim_trip.py` | A trip without network, read back from the card; real trips too when they are on the laptop |
| `test_sim_net.py` | Late or lost networks, NAS down, upload cut, card failing during a trip |
| `test_sim_boot.py` | Sleep with work left, updates confirmed, rolled back or refused, power cut, battery guard |
| `test_sim_scheduled.py` | Wake-up after 6 h asleep |
| `test_sim_wakes.py` | Wake-up log, up to the NAS; a network that refuses the board, too much to send, the car used right after an update |
| `test_sim_usb.py` | Head unit reading the key, off and on again during a trip, key overloaded, laptop asking for the bridge, then for the service commands |
| `test_sim_poll.py` | Engine computer silent for a while, request never answered, CAN driver refusing, arbitration lost, errors on the bus, another list from the NAS |
| `test_sim_stopstart.py` | Stop & Start: one press per ignition, when the engine computer reads the button, the driver first, no effect, refused, lost on the bus, turned off from the NAS |
| `test_sim_days.py` | Days drawn at random, with several of these at once: nothing lost, nothing transmitted but the white list and one press per ignition. `DCIPHER_DAYS=400` for more of them, `DCIPHER_DAY=N` for the one that a failure names |
| `test_sim_coverage.py` | Share of `main/` run, held above a floor |
| `test_hardware_layer.py` | Only `board*.c` reach the hardware |
| `test_keydisk.py`, `test_keylive.py` | The [key](../../components/key/README.md) alone, not simulated: its disk, its decoding |

## Replay file

18-byte records, little-endian:

| Bytes | Field |
|---|---|
| 0 to 3 | Uptime, ms |
| 4 to 7 | Identifier |
| 8 | Flags: 1 extended, 2 remote |
| 9 | DLC |
| 10 to 17 | Data |
