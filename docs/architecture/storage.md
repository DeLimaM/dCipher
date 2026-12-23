# Storage

## One trip, one database

```mermaid
erDiagram
    SESSION {
        int id PK "always 1"
        text started_utc
        text ended_utc "empty while the trip runs"
        text iface
        text mode
        text vin
        text defs_version
        text defs_sha256
        text raw_file
        text tool_version
    }
    SIGNAL {
        text name PK
        text label
        text unit
        text source
    }
    SAMPLE {
        real ts
        text signal "signal name"
        real value
    }
    EVENT {
        real ts
        text kind
        text detail
    }
    SIGNAL ||--o{ SAMPLE : "measured by"
```

The index `sample_signal_ts (signal, ts)` serves the reads of a signal.

| File of a trip | Content |
|---|---|
| `<id>.log` | Every frame, [candump format](../protocols/trip-format.md#candump) |
| `<id>.sqlite` | Decoded values |
| `<id>.redecode.sqlite` | Decoded again with newer definitions; shown instead of the first |
| `<id>.bin` | Trip from the board, [binary format](../protocols/trip-format.md) |
| `<id>.dids.json` | Inventory of identifiers (laptop) |
| `.cache/` | [Prepared answers](../performance.md#what-is-kept), rebuilt if deleted |

`<id>` is the UTC start, such as `20261108T132228Z`. Laptop: `~/.local/share/voiture-ecu/sessions/`.

## On the NAS

`/mnt/apps/dCipher/`; only `data/` is backed up.

| Folder | Content |
|---|---|
| `src/` | The code that runs |
| `config/` | `ingest-token`; `board.env`, the [board's settings](../nas/board-settings.md) |
| `keys/` | Signing key, provisioning settings; never mounted in a container |
| `data/sessions/` | The trips |
| `data/archive/` | Whole bus sent by the board |
| `data/bus/` | State of the [cutting into trips](../reception.md) |
| `data/firmware/` | [Image offered to the board](../nas/firmware-update.md), and the one before |
| `data/status/` | [What the board says of itself](../board-status.md#files-in-datastatus) |
