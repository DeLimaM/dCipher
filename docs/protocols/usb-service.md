# Service commands on USB

Bridge only, CAN channel **closed** (BELL otherwise). None can reach the bus. On the laptop:
[`dcipher board`](../commands.md#board-plugged-in-over-usb-dcipher-board).

```mermaid
sequenceDiagram
    participant L as dcipher board
    participant F as Bridge
    L->>F: C, closes the channel
    L->>F: XI
    F-->>L: XI firmware list storage waiting sectors overwritten errors
```

| Command | Answer |
|---|---|
| `XI` | Above; storage: `sd`, `flash`, or `none` (nothing is kept) |
| `XD` | `XD ready detect MB card sectors next first_unsent overwritten reread new`; `XD absent detect`; `XD failed detect` |
| `XT erase` | **Erases the archive.** `XT ok positions 0 MB`, or `XT bad positions fake MB` (-1: write refused) |
| `XV`, `XS`, `XO` | [Sleep](../../firmware/sleep-commands.md) |
| Other | `XE unknown` |

`XT erase` stamps 80 blocks of a 32 GB card with their address and reads them back: a card whose real size is smaller
than announced shows blocks written over each other.
