# Receiving a trip on the NAS

The board sends the whole bus, as it recorded it; the NAS alone derives trips and signals from it.

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    actor Board
    participant C as :ArchiveController
    participant R as :ReceiveArchive
    participant A as :ArchiveStore
    participant T as :CuttingThread

    Board->>C: PUT /api/archive, 128 sectors, compressed
    Note right of C: inflates, checks the count and the hash
    C->>R: execute(card, first, body, arrival)
    R->>A: receive(card, first, body)
    Note right of A: checks every sector, then writes
    A-->>R: ArchiveResult
    R-)T: cut(card, written, arrival)
    R-->>C: ArchiveResult
    C-->>Board: 200, next sector expected
```

The board never waits for the cutting. Classes: [`web/reception`](nas/classes/web-reception.md),
[`application/reception`](nas/classes/application-reception.md),
[`infrastructure/archive`](nas/classes/infrastructure-archive.md).

## Cutting what was received

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    participant T as :CuttingThread
    participant K as :CutArchive
    participant S as :CaptureStore
    participant D as :DateCapture
    participant M as :TripAssembler
    participant U as :TripCutter

    T->>K: execute(card, written, arrival)
    loop each piece written
        K->>S: received(piece, arrival)
        opt new capture
            S->>D: execute(capture, arrival)
            D-->>S: TripTime
            S->>M: follow(name, meta)
            S->>M: extend(name, approximate)
        end
        S->>M: feed(data)
        loop each frame
            M->>U: feed(ts, can_id, data)
            U-->>M: Cut, started or ended
        end
    end
```

How a capture is dated: [`nas/dating.md`](nas/dating.md).

## From the first to the last frame of a trip

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    participant M as :TripAssembler
    participant N as :NameTrip
    participant L as :LiveSession
    participant R as :TripRebuilder
    participant P as :PublishTrip
    participant F as :SessionFolder
    participant C as :ClockCalibrationFile

    alt trip started
        M->>N: execute(start)
        N-->>M: session id
        M->>L: «create»
    else trip open
        M->>L: write(record, ts)
        Note right of L: on the dashboard, incomplete
    else trip ended
        M->>L: close()
        M->>R: «create»
        M->>R: write(out)
        M->>P: execute(session_id, built, truncated, when)
        P->>F: publish(session_id, built, truncated, when)
        Note right of F: .bin kept, .log and .sqlite decoded
        F-->>P: ClockReading
        P->>C: save(calibration)
    end
```

Classes: [`infrastructure/captures`](nas/classes/infrastructure-captures.md),
[`infrastructure/sessions`](nas/classes/infrastructure-sessions.md). Who builds them:
[`composition`](nas/classes/composition.md).

## Where a trip starts and ends

```mermaid
stateDiagram-v2
    direction LR
    state "Published, can reopen" as Settled
    [*] --> Open: frame [engine ≥ 300 rpm]
    Open --> Published: frame [engine off for 2 min]
    Open --> Settled: tick [nothing received for 150 s]
    Settled --> Open: piece [same capture, under 2 min after the last engine speed]
    Settled --> Published: new capture
    Published --> [*]
```

| Rule | Value | Where |
|---|---|---|
| Engine running | 300 rpm | `TripCutter`, `RPM_RUNNING` |
| Engine off, or data missing, that ends a trip | 2 min | `TripCutter`, `CUT_AFTER_S` |
| Kept after the last engine speed | 5 s | `TripCutter`, `TAIL_S` |
| Time going back, that ends a trip | 1 s | `TripCutter`, `BACKWARDS_S` |
| New capture starting before the open trip's last frame, that ends it before the capture joins | 1 s | `CaptureStore`, `BACKWARDS_S` |
| Silence of the board, that settles a trip | 150 s | `CaptureStore`, `SETTLE_SECONDS` |

- A power cut does not end a trip: the next capture continues it if it starts in time.
- A capture of an earlier boot, without the board's time, is dated on its reception: sent in the same chunk as the next
  boot's capture, it would end after that one starts. Such a capture never joins the open trip, whose own captures
  would otherwise be rewritten with its frames.
- Reopened, a trip keeps its identifier and is written again whole.
- Frames before the engine starts stay in the capture, not in the trip.
- The database of an open trip uses a classic journal, not WAL: the dashboard reads it from a read-only mount.
- Trips already published are not cut again when a rule changes.

## When something goes wrong

| Event | What the NAS does |
|---|---|
| Damaged sector, wrong hash | Refuses the chunk (422), writes nothing |
| Chunk sent twice | Recognises it, counts it as `duplicate` |
| Sectors missing | Closes the capture; what follows without its start is counted as `orphans` |
| Unreadable capture | Leaves it out of the cutting; the archive keeps it |
| Disk full, no memory | Puts the cutting of this card aside, starts again from the archive every 5 min; still acknowledges the board |
| Service restarted | Cuts what was waiting, from the archive |

## See also

Wake-ups and status of the board: [`board-status.md`](board-status.md). Routes and formats:
[`protocols.md`](protocols.md#13-http-reception). Board on the laptop's USB:
[`application.md`](application.md#board-plugged-in-over-usb-dcipher-board).
