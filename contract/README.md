# Contract with the program of the head unit

What the board gives to the program that runs on the MediaNav, and what it reads back. The board plays the unit's USB
key; the three files below are all the two know of each other.

```mermaid
flowchart LR
    subgraph BOARD["«device» Board: dCipher"]
        KEY["«component»<br/>USB key"]
    end
    subgraph UNIT["«device» MediaNav"]
        PROGRAM["«component»<br/>program: dTour"]
    end
    KEY -->|"ULC2_recovery.exe<br/>the program itself"| PROGRAM
    KEY -->|"values.txt<br/>values, every 50 ms"| PROGRAM
    PROGRAM -->|"ULC2_recovery.log<br/>what it did"| KEY
```

This folder belongs to dCipher. The program has its own repository, dTour, with a copy of this folder.

| File here | Content |
|---|---|
| [`values.json`](values.json) | The values the board can give: key, meaning, unit |
| [`examples.json`](examples.json) | Records to accept, with what they hold, and records to refuse |
| [`values_file.py`](values_file.py) | Writes and reads records; a made-up drive for tests |

## `values.txt`

One record of 1024 bytes, always at the same place of the key.

```
DCV1 1287
speed_can 87
boost_rel_bar 0.42
link_fps 1480
END 1287 10dd
```

| Part | Rule |
|---|---|
| First line | `DCV1`, the version of this layout, then the number of the record, 1 to 4294967295 |
| One line per value, in any order | Key, one space, value |
| Key | 1 to 19 characters, among those of `values.json` |
| Value | 1 to 11 printable characters without space: a number (`87`, `-0.12`), or a word for the versions |
| Last line | `END`, the same number, then the sum of the bytes before `END`, modulo 65536, 4 lowercase hex digits |
| After it | Newlines up to 1024 bytes |

| The board | The program |
|---|---|
| Gives a whole record to a read that starts at the first byte | Reads the 1024 bytes at once, without the system's cache |
| Changes the number with each record, every 50 ms | Takes a number it has already seen for the same record |
| Leaves the record as it is when the bus is silent | Judges by itself when its values are too old |
| Leaves out a value it does not have | Shows it as missing, never as zero |
| May give keys the program has never heard of | Skips them |
| | Refuses a damaged record, or one of another version, and keeps the previous one |

A unit is the one of `values.json`, whatever the key says: `power_kw` is in hp. The number of decimals is not promised.
`status` marks a value never seen filled by the car (`unseen`) or not checked yet (`unverified`).

## What may change

| Change | Version | The program already in the car |
|---|---|---|
| A new value | Same | Skips it |
| A value the board no longer gives | Same | Shows it as missing |
| Another meaning or another unit | Same, under a **new key**: a key never changes meaning | Skips it |
| Another layout of the record | `DCV2` | Refuses every record, and says so |

The board has room for 24 values of the car, besides those it gives of itself (`link_*`).

To add a value: `KEYS` in `live_table.py`, then `firmware/tools/gen_tables.py`, which writes `values.json`; a new
firmware; then the copy in dTour.

## `ULC2_recovery.exe`

| The program | The board |
|---|---|
| One file, 16 MiB at most, less than what is left in the image of the firmware | Embeds it as it is (`DASH_EXE`), without looking inside |
| Is started by the unit a few seconds after the key arrives | Shows it under this name, the one the unit looks for |
| Quits when its own file is gone: the key was pulled out | |

## `ULC2_recovery.log`

The program writes text next to itself. The board keeps it in memory (2 MiB, lost with the power), reads it back about
once a minute while it changes, and counts these lines, each `<milliseconds> <text>`:

| Text | Means |
|---|---|
| `start` | The program started |
| `state <from> -> <to>` | Its values became live, old or absent |
| `seq <number>` | It has shown this record; from time to time, not for each |
| `read: <why>` | It refused a record or could not read it |

Any other line is free. The program may write other files: they are kept the same way, and nobody reads them. Once the
memory is full, a write fails. Writes to `values.txt` and to `report.txt`, the board's own report, are ignored.
