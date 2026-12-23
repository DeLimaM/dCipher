# Receiving a trip on the NAS

The board sends the whole bus, as it recorded it; the NAS alone derives trips and signals from it.

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    actor Board
    participant C as web/reception.py
    participant A as :ArchiveStore
    participant T as :CuttingThread

    Board->>C: PUT /api/archive, 128 sectors, compressed
    Note right of C: inflates, checks the count and the hash
    C->>A: receive(card, first, body)
    Note right of A: checks every sector, then writes
    A-->>C: ArchiveResult
    C-)T: cut(card, written, arrival)
    C-->>Board: 200, next sector expected
```

The board never waits for the cutting. Code: [`web/reception`](nas/classes/web-reception.md),
[`application/reception`](nas/classes/application-reception.md),
[`infrastructure/archive`](nas/classes/infrastructure-archive.md).

## Cutting what was received

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    participant T as :CuttingThread
    participant K as :CutArchive
    participant S as :CaptureStore
    participant D as domain/dating.py
    participant M as :TripAssembler
    participant U as :TripCutter

    T->>K: execute(card, written, arrival)
    loop each piece written
        K->>S: received(piece, arrival)
        opt new capture
            S->>D: date_trip(trip, arrival, calibration)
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

When a trip starts and ends: [`nas/cutting.md`](nas/cutting.md). How a capture is dated:
[`nas/dating.md`](nas/dating.md).

## From the first to the last frame of a trip

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    participant M as :TripAssembler
    participant N as application/reception.py
    participant L as :LiveSession
    participant R as :TripRebuilder
    participant F as :SessionFolder
    participant C as :ClockCalibrationFile

    alt trip started
        M->>N: free_name(start, trips, open_trips)
        N-->>M: session id
        M->>L: «create»
    else trip open
        M->>L: write(record, ts)
        Note right of L: on the dashboard, incomplete
    else trip ended
        M->>L: close()
        M->>R: «create»
        M->>R: write(out)
        M->>N: publish_trip(trips, clock, session_id, built, truncated, when)
        N->>F: publish(session_id, built, truncated, when)
        Note right of F: .bin kept, .log and .sqlite decoded
        F-->>N: ClockReading
        N->>C: save(calibration)
    end
```

Code: [`infrastructure/captures`](nas/classes/infrastructure-captures.md),
[`infrastructure/sessions`](nas/classes/infrastructure-sessions.md). Who builds them:
[`composition`](nas/classes/composition.md).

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

[Status of the board](board-status.md) · [Routes](protocols/reception-api.md) ·
[Board on the laptop's USB](commands.md#board-plugged-in-over-usb-dcipher-board)
