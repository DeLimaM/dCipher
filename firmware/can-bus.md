# CAN bus: what the firmware may do

`main/board_can.c` and `components/slcan/`. Bridge and recorder share them.

```mermaid
stateDiagram-v2
    state "Closed, transceiver in standby" as Closed
    state "Listen-only, no TX pin" as Listen
    state "Normal, acknowledges frames" as Normal
    state "Bus-off" as Off
    [*] --> Closed
    Closed --> Listen: default
    Closed --> Normal: POLL=1, or O on the bridge
    Listen --> Closed: close
    Normal --> Closed: close
    Normal --> Off: too many errors
    Off --> Closed: close, never recovers alone
```

## Read-only guard

Every frame sent goes through `slcan_tx_allowed`, but [one press of a button](stop-start.md), which has its own guard.
Refused: nothing on the bus.

| Check | Allowed |
|---|---|
| Identifier | `7DF`, `7E0` to `7E7`, 11 bits |
| Content | ISO-TP single frame, or flow control |
| Service | `01`, `03`, `09`, `19`, `22`, with the lengths of the whitelist |

The rules are generated from `src/dcipher/domain/signals/whitelist.py`, and the tests replay the Python verdicts
(`test/host/whitelist_corpus.h`): the two sides cannot drift apart. All the barriers:
[`docs/architecture/read-only.md`](../docs/architecture/read-only.md).

## Transmitting

| Choice | Why |
|---|---|
| 16 attempts at most, within 100 ms, counted by the firmware | The S3 driver knows only one attempt or endless ones, and `7E0` has the lowest priority on the bus |
| TX pin driven high outside normal mode, level set before the output | No dominant pulse on the bus |
| Before `app_main` (about 100 ms) | The line is not driven: the pull resistors decide |

## Bit timing

500 kbit/s: 20 quanta of 100 ns, sample point at 85 %, **SJW = 3** (`CAN_TIMING`). The driver computes SJW = 1, too
short to follow the car's bus: the controller loses sync and drops frames, even in listen-only.

## Status flags (`F` command)

| Bit | Meaning |
|---|---|
| `0x04`, `0x20` | Error warning, error passive. `0x24` is normal in listen-only (S3 erratum) |
| `0x08` | Overrun: queue full, or host too slow |
| `0x40` | Arbitration lost, then retried: normal alone |
| `0x80` | Bus error, or frame lost after 16 attempts |
