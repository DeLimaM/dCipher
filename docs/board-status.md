# Board status on the dashboard

"Board" button of the header, on the NAS only (`--board-status`); a click opens the details.

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    actor Board
    participant D as :DeviceController
    participant S as :SaveBoardStatus
    participant W as :WakeJournal
    participant F as :DeviceStatusFile
    participant J as :BootJournal
    participant H as :HeapJournal

    Board->>D: POST /api/device, every 30 s while connected
    D->>S: execute(message, now)
    S->>W: save(records, received)
    W-->>S: highest record kept
    S->>F: read()
    F-->>S: previous BoardStatus
    opt new boot
        S->>J: add(status)
    end
    opt memory reported
        S->>H: add(status)
    end
    S->>F: save(status)
    S-->>D: wake-up records to acknowledge
    D-->>Board: 200, wakes_ack
```

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    actor Browser
    participant C as :BoardController
    participant S as :ShowBoardStatus
    participant F as :DeviceStatusFile
    participant H as :HeapJournal
    participant P as :BoardPresenter

    Browser->>C: GET /api/board, every 10 s
    C->>S: execute()
    S->>F: read()
    F-->>S: BoardStatus
    S->>H: last_upload()
    H-->>S: UploadRun
    S-->>C: BoardStatus, UploadRun
    C->>P: present(status, upload, now)
    P-->>C: state, sentence, facts by section
    C-->>Browser: JSON
```

Classes: [`application/board`](nas/classes/application-board.md), [`domain/board`](nas/classes/domain-board.md),
[`infrastructure/board`](nas/classes/infrastructure-board.md),
[`web/dashboard/board`](nas/classes/web-dashboard-board.md).

## State of the button

The first that applies:

| State | When |
|---|---|
| `NEVER` | No status yet |
| `UPLOADING` | Status says `uploading`, less than 2 min ago |
| `ALERT` | Archive failure, write errors, sectors overwritten before upload, records lost, bus-off, frames lost |
| `WAITING` | Sectors not sent yet |
| `OK` | Everything sent |

`last_error` alone is no alert: the board keeps it even after a successful upload.

## Last upload

Line of the "Archive" section, kept until the next upload: its end, and under it the megabytes sent, the duration,
what was left and the network.
`UploadRun` draws it from the end of `heap.jsonl`: consecutive `uploading` statuses of one boot, less than 2 min
apart, then the status after them. The board sends one status every 30 s, hence the precision of the duration.
An upload cut before its end shows `MB left`; a stop out of reach of any known Wi-Fi is no upload and shows nothing.

## Next scheduled wake-up

The board sleeps 6 h at a time and never says when it falls asleep: the NAS works it out (`NextWakeUp`).

| Last status | Wake-up expected |
|---|---|
| Archive sectors still waiting | 6 h after, in a 15 min window |
| After a scheduled wake-up, nothing to send | 6 h after that status, exactly |
| Otherwise | 6 h after, in a 5 min window |
| Nothing 10 min after the window | Counted as "without contact" (trip, known Wi-Fi out of reach, battery under 12.2 V); next one shown, window 5 min wider |
| Capture, bridge, update | None |

## Files in `data/status/`

| File | One line per | Holds |
|---|---|---|
| `device.json` | (last status only) | the whole status |
| `boots.jsonl` | boot | why it restarted (`reset`), `crash` and its call stack, `sleep`, `uptime_ms`, `firmware` |
| `wakes.jsonl` | boot | why it woke, its sleep before, how its last network pass ended; completed at the next contact |
| `heap.jsonl` | status with `heap` | `heap`, `cpu`, `phase`, `frames`, `captures`, `poll`, `state`, `upload_done`, `unsent`, `archive_uploads_ok`, `archive_uploads_failed`, `archive_lost`, `last_error`, `rssi`, `ssid`, `relay`, `ota` |

`wakes_ack` lets the board drop the records the NAS keeps. Fields of a status:
[`nas/device-status.md`](nas/device-status.md).
