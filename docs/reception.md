# Receiving a trip on the NAS

The board sends the whole bus, as it recorded it; the NAS alone derives trips and signals from it.

```mermaid
flowchart LR
    A[("archive<br/>the captures")] -->|"cut, date"| B[("<b>id.bin</b><br/>the trip alone")] -->|"decode, describe"| T[("<b>id.trip</b><br/>what the pages show")]
```

Each step can be done again from the one before: a file lost, or made by an older code, is simply made again.

## Receiving

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    actor Board
    participant C as web/reception.py
    participant A as :ArchiveStore
    participant T as :BackgroundTrips

    loop until the board has nothing left
        Board->>C: PUT /api/archive, 128 sectors, compressed
        Note right of C: inflates, checks the count and the hash
        C->>A: receive(card, first, body, arrival)
        Note right of A: checks every sector, then writes
        A-->>C: ArchiveResult
        C-)T: expect(card)
        C-->>Board: 200, next sector expected
    end
    Board->>C: POST /api/device, its status
    C-)T: upload_over()
```

The board never waits for the trips. They are made once the board reports the end, or after 150 s of silence. Code:
[`web/reception`](nas/classes/web-reception.md), [`infrastructure/archive`](nas/classes/infrastructure-archive.md),
[`infrastructure/background`](nas/classes/infrastructure-background.md).

## Making the trips

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    participant T as :BackgroundTrips
    participant R as :ArchiveToTrips
    participant G as :CutLedgerFolder
    participant A as :ArchiveStore
    participant U as :ArchiveCutter
    participant F as :TripFolder
    participant M as :TripMaker

    T->>R: run(card)
    R->>G: read(card)
    G-->>R: CutState
    R->>A: captures(card, since)
    A-->>R: captures since the last settled trip
    R->>U: cut(captures, resume)
    loop each trip found
        R->>F: keep_recording(trip_id, span)
        F-->>R: Recording, or None if nothing changed
        opt new, or longer than before
            R->>M: make(trip_id, recording)
            M->>F: save(trip)
        end
    end
    R->>G: save(card, state)
```

Nothing is held in memory from one run to the next: run again on the same archive, it changes nothing. Where a trip
starts and ends: [`nas/cutting.md`](nas/cutting.md). How a capture is dated: [`nas/dating.md`](nas/dating.md). What
`make` does: [`nas/decoding.md`](nas/decoding.md). Code: [`application/trips`](nas/classes/application-trips.md).

## When something goes wrong

| Event | What the NAS does |
|---|---|
| Damaged sector, wrong hash | Refuses the chunk (422), writes nothing |
| Chunk sent twice | Recognises it, counts it as `duplicate` |
| Sectors missing | Closes the capture; what follows without its start is counted as `orphans` |
| Unreadable capture | Leaves it out of the cutting; the archive keeps it |
| Upload cut off | Makes the trip with what has arrived; makes it again, longer, when the rest comes |
| Disk full, no memory | Tries again every 5 min; still acknowledges the board |
| Service restarted | Goes through the archive of each card again, from the last settled trip |

## See also

[Status of the board](board-status.md) · [Routes](protocols/reception-api.md) ·
[Board on the laptop's USB](commands.md#board-plugged-in-over-usb-dcipher-board)
