# Archive of the board

A ring of 4 KB sectors, no file system. Board: `components/tripcore/tcarchive.c`; NAS: `infrastructure/archive.py`.
States of a sector: [`firmware/microsd.md`](../../firmware/microsd.md#states-of-a-sector).

```mermaid
flowchart LR
    subgraph CARD["microSD"]
        direction LR
        C0["Block 0<br/>checkpoint"] --> C1["Block 1<br/>checkpoint"] --> G["free"] --> S1["Block 2048<br/>sector"] --> S2["sector"] --> S3["..."]
    end
    S3 -.->|"back to the start"| S1
```

In internal memory, the checkpoints take the first two sectors and the data follows.

| Offset | Size | Sector header |
|---|---|---|
| 0 | 4 | `DCAR` |
| 4 | 4 | Archive identifier, drawn at formatting |
| 8 | 4 | Sector number, always increasing |
| 12 | 4 | Number of the capture |
| 16 | 2 | Length of the data, 4,064 at most |
| 18 | 1 | Bit 0: first sector of a capture, or of a chunk after a loss |
| 20 | 4 | CRC32 of the first 20 bytes, then the data |
| 24 | 8 | `FF` |
| 32 | 4,064 | Data in the [trip format](trip-format.md), padded with 0 |

## Checkpoint

Where the ring stood: head, next number, first number the NAS has not confirmed. Two copies written in turn (`DCSB`), the
latest valid one wins.

| Written | Why |
|---|---|
| Every 256 sectors, written or confirmed | Boot only reads again what came after, not 32 GB |
| Before sleep, before reusing a sector just sent | Nothing forgotten |

After a power cut, some sectors may be sent again: the NAS recognises them.
