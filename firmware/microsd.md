# Archive: microSD, otherwise internal memory

The whole bus, kept until the NAS has it. Code: `main/archive.c`, `components/tripcore/tcarchive.c`.

```mermaid
stateDiagram-v2
    state "microSD" as Card
    state "Internal memory" as Flash
    state "Failed: nothing kept" as Failed
    [*] --> Card: card found at boot
    [*] --> Flash: no card
    Card --> Flash: 3 failed writes in a row
    Flash --> Failed: internal memory fails too
```

| | microSD, 32 GB | Internal memory, 12.5 MB |
|---|---|---|
| Holds | Hundreds of hours of bus | About 15 min |
| Longer trip without a network | Kept whole | Oldest sectors overwritten |

Back to the card at the next boot only. Volume: about 45 MB per hour of driving, a third of it once compressed.

## States of a sector

```mermaid
stateDiagram-v2
    state "In memory" as Ram
    state "Written, waiting" as Waiting
    state "Sent" as Sent
    state "Overwritten, counted" as Over
    state "Lost, counted" as Lost
    [*] --> Ram: frames
    Ram --> Waiting: buffer full, capture closed
    Ram --> Lost: 1 MB of buffers all in use
    Waiting --> Sent: hash returned by the NAS
    Waiting --> Over: ring full
    Sent --> [*]: reused
```

No file system: a ring of 4 KB sectors, each with its CRC. A power cut damages the current one only. Bytes, checkpoints:
[`docs/protocols/archive-format.md`](../docs/protocols/archive-format.md).

## Putting a card in

1. Insert it **before** plugging in the WiCAN: it is only looked for at boot.
2. WiCAN on the OBD port, ignition off, USB-C to the laptop: `dcipher board sd` shows `ready`.
3. `dcipher board sd-check --erase`: writes and reads back 80 blocks. `FAILED`: the card is smaller than it announces,
   return it.
4. Drive, then look at the board button of the dashboard: records lost must stay at 0.

| Pin | GPIO |
|---|---|
| CLK, CMD | 21, 47 |
| D0 to D3 | 14, 13, 12, 48 |
| Card detect | 40, shown by `XD`, not used to decide |

USB commands `XD` and `XT erase`: [`docs/protocols/usb-service.md`](../docs/protocols/usb-service.md).
