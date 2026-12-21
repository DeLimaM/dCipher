# Fields of a board status

Body of `POST /api/device`: one JSON object, every field optional. What the NAS does with it:
[`board-status.md`](../board-status.md).

```mermaid
%% uml classes LR: BoardStatus WakeRecord StatusBlock | BoardAlert BoardState
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class BoardStatus {
        +arriving(message, now) BoardStatus$
        +reception_date: str
        +reception_time: float | None
        +phase: str
        +unsent_sectors: int
        +reports_memory: bool
        +alert: BoardAlert | None
        +starts_new_boot(previous) bool
        +age(now: float) float | None
        +state(now: float) BoardState
    }
    class WakeRecord {
        +sent_in(message) list[WakeRecord]$
        +is_readable: bool
        +has_boot: bool
        +boot: int
        +sequence: int
        +is_complete: bool
        +replaces(kept: WakeRecord) bool
        +dated(received, kept) WakeRecord
    }
    class StatusBlock {
        +values: dict[str, Any]
        +of(value: Any) StatusBlock$
        +get(key: str, default: Any) Any
        +block(key: str) StatusBlock
        +count(key: str) int
        +has_count(key: str) bool
        +only(keys: Iterable[str]) StatusBlock
        +without() StatusBlock
        +with_fields() StatusBlock
    }
    class BoardAlert {
        <<enumeration>>
    }
    class BoardState {
        <<enumeration>>
    }
    BoardStatus --> "1" StatusBlock : +content
    BoardStatus ..> BoardAlert : «use»
    BoardStatus ..> BoardState : «use»
    WakeRecord --> "1" StatusBlock : +content
```

| Field | Content |
|---|---|
| `boot` | Number drawn at each boot |
| `reset`, `crash`, `sleep_scheduled` | Why it booted; cause and call stack of a crash; wake-up after 6 h asleep |
| `phase` | What the board is doing: state of its state machine (`tst_name`, `tripstate.c`) |
| `state`, `upload_done`, `upload_total` | `uploading`, and progress in sectors: not to be confused with `phase` |
| `upload` | Since boot: `raw_kb` read from the archive and acknowledged, `sent_kb` of it on the link, `deflate_ms` spent compressing, `put_ms` spent in the uploads; `plain`: chunks go raw (NAS without `archive_deflate`, a compressed chunk refused, or no memory); `stack_free`: lowest free stack of the network task, in bytes |
| `archive` | Whole bus kept by the board; `unsent`: sectors the NAS does not have |
| `sleep` | Sleep it woke from; `reason`: 1 voltage, 2 bus, 3 scheduled |
| `config`, `plan` | Settings `applied` and `stored` (etags); origin of the polling list |
| `poll` | Since boot: `requests` sent, `answers`, `timeouts`, `refused` (negative answers), `unsent` (refused by the CAN driver), `pauses` |
| `ssid` | Network of the connection |
| `ota` | [Firmware update](firmware-update.md) |
| `wakes`, `wakes_dropped` | Wake-up records not acknowledged yet, oldest first; records overwritten before that |
| `heap`, `cpu`, `key` | Below |

## `wakes`: one record per boot

`seq`, `boot`, `reset`, `woke`, `naps` (2 s naps of the sleep before), `enter_mv`, `wake_mv`, `min_mv`, `held`,
`awake_ms`, `captures`, `net` (end of the last network pass), `passes`, `slept` (`awake` until complete). Format:
`tripwake.h`.

## `heap`: internal RAM, in bytes (`tripheap.h`)

| Field | Content |
|---|---|
| `internal_free`, `largest` | Free now; largest free block |
| `internal_min` | Lowest since boot |
| `link_min`, `last_link_min` | Lowest of the connection in progress, of the previous one |
| `refused`, `refused_size`, `refused_caps`, `refused_in` | Allocations refused since boot; the last one |

A minimum adds up the lowest point of every region, reached at different moments: a floor. `malloc` falls back to
PSRAM: only `refused` means a failure.

## `cpu`: load since boot (`tripcpu.h`)

Two phases: `capture` (recording, no network) and `link` (Wi-Fi scan and connection); absent if never counted.

| Field | Content |
|---|---|
| `seconds` | Seconds counted |
| `load_permille`, `peak_permille` | Mean and busiest second of each core, in thousandths |
| `over_500`, `over_800` | Seconds above these loads |
| `frames_per_s`, `peak_frames_per_s` | CAN frames received |

Interrupts taken during the idle task count as idle: the figure is a floor.

## `key`: MediaNav key

[`protocols.md`](../protocols.md#raw-bus-to-the-medianav-key).
