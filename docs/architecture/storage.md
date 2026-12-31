# Storage

## A trip, two files

| File of a trip | Content | If lost |
|---|---|---|
| `<id>.bin` | Recording of the board, cut from the archive, [binary format](../protocols/trip-format.md) | Cut again |
| `<id>.log` | Recording of the laptop, [candump format](../protocols/trip-format.md#candump) | Nothing replaces it |
| `<id>.trip` | What the dashboard shows of it, below | Made again |

`<id>` is the UTC start, such as `20261108T132228Z`. Beside them: `all-trips.gz`, the All trips page, and on the laptop
`<id>.dids.json`, the inventory of identifiers. Laptop: `~/.local/share/voiture-ecu/sessions/`.

## The `.trip` file

An SQLite database, written whole, then put in place of the previous one: no reader sees half a trip.

```mermaid
erDiagram
    TRIP {
        text version "code and definitions that made it"
        text origin "how it is dated"
        text description "its line in the list"
        blob totals "what it adds to All trips"
    }
    SIGNAL {
        text name PK
        text label
        text unit
        text source
        blob times
        blob vals
    }
    EVENT {
        real ts
        text kind
        text detail
    }
    ANSWER {
        text kind PK "data, stats, events"
        text etag
        blob compressed "sent as it is to the browser"
    }
    TRIP ||--o{ SIGNAL : "recorded"
    TRIP ||--o{ EVENT : "recorded"
    TRIP ||--|{ ANSWER : "shown as"
```

- `times` and `vals`: 64-bit floats, compressed. A signal is read at once, never value by value.
- `version` changes with the definitions and with the code listed in `TRIP_CODE` (`composition/recorded_trips.py`): a
  file made by another version is [made again](../performance.md#what-is-kept).

## On the NAS

`/mnt/apps/dCipher/`; only `data/` is backed up.

| Folder | Content |
|---|---|
| `src/` | The code that runs |
| `config/` | `ingest-token`; `board.env`, the [board's settings](../nas/board-settings.md); `network.env`, the addresses used by the deployment |
| `keys/` | Signing key, provisioning settings; never mounted in a container |
| `data/archive/` | Whole bus sent by the board, a file per capture, and beside each how it arrived (`.arrival.json`) |
| `data/cuts/` | Where the [cutting](../nas/cutting.md) of each card stands, and the names given to its trips |
| `data/sessions/` | The trips |
| `data/firmware/` | [Image offered to the board](../nas/firmware-update.md), and the one before |
| `data/status/` | [What the board says of itself](../board-status.md#files-in-datastatus) |
