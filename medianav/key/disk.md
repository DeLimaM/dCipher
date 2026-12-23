# The disk of the key (`core/keydisk.c`)

One FAT32 volume of 33 MiB, never stored: each sector is computed when it is read.

```mermaid
flowchart LR
    MBR["0<br/>partition table"] --> BOOT["2048<br/>boot sector"] --> FAT["2080, 2600<br/>two FATs"] --> ROOT["3120<br/>root folder"]
    ROOT --> EXE["3121<br/>ULC2_recovery.exe"] --> VAL["values.txt<br/>2 sectors"] --> REP["report.txt<br/>24 sectors"]
```

The FATs and the folder never change: the unit may keep them in its cache. Only the record and the report move.

## One read, one write

```mermaid
sequenceDiagram
    participant U as MediaNav
    participant K as Key
    U->>K: read, first sector of values.txt
    Note over K: record of the moment, frozen
    K-->>U: sector
    U->>K: read, second sector
    K-->>U: same record
    U->>K: write, its log
    alt room in the overlay, 2 MiB
        Note over K: kept until power off
        K-->>U: done
    else overlay full
        K-->>U: write fault
    end
```

| Written to | Result |
|---|---|
| `values.txt`, `report.txt` | Ignored |
| Elsewhere | Kept in memory (the overlay) and read back from it: the unit sees a normal key |

Without memory for the overlay, the key shows itself write protected: `dash.exe` stops on a failed write, not on a
protected key.
