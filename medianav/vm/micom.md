# MICOM of the virtual unit

The unit's microcontroller: power, buttons, settings, anti-theft. It talks to `MicomManager.exe` over UART1. With
`micom=on`, the machine answers in its place.

```mermaid
sequenceDiagram
    participant M as MicomManager.exe
    participant V as Machine
    M->>V: boot poll
    V-->>M: A6, then the boot flags
    M->>V: read, item number
    V-->>M: value of the item
    M->>V: write, item number, value
    V-->>M: A6
    Note over V: wrong sum: no answer
```

Frame: `AA`, manager and group, command, length, data, XOR of what precedes. `A6` alone acknowledges.

| Item | Value |
|---|---|
| In the table (`micom-table=FILE`, format in `micom.py`) | The table's |
| Not in it | Zeros, logged once |

## Boot flags decide what shows

| Flags | The unit |
|---|---|
| `boot 0004` | Unlocked: **the one to use** |
| Bit 0 set, bit 2 clear | Locked at once: radio code screen |
| None | Locks after the anti-theft delay, 60 s; `MicomManager.exe` then freezes |

A table made from a real unit holds personal data (VIN, radio code): it stays out of the repository.

`python3 -I vm/micom.py decode CAPTURE` lists the frames of the second `-serial`.
