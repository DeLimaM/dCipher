# Polling the engine computer

Off by default: the board only listens. `POLL=1` at [provisioning](settings.md) turns it on; the NAS can turn it off,
never on. Code: `tc_poll_*` in `components/tripcore/tripcore.c`.

```mermaid
stateDiagram-v2
    state "Asked at its period" as Active
    state "Paused, asked every 10 s" as Paused
    state "Dropped for the trip" as Dropped
    [*] --> Active: engine running
    Active --> Paused: 5 silences, had answered
    Active --> Dropped: 5 silences, never answered
    Active --> Dropped: 3 refusals, out of range
    Paused --> Active: first answer
```

Each change is an [event](../docs/protocols/trip-format.md) of the capture, so that the dashboard can explain a hole.

| Rule | Value |
|---|---|
| Engine running | A bus frame shows it: `186`, 300 rpm, given with the list |
| Pace | One request at a time, 50 ms apart at least |
| Refused by the CAN driver | Not a silence: nothing asked for 500 ms |
| Bus-off, error state, service refused | Polling stops until the next engine start |
| Engine stopped for over 2 min | Everything starts over |
| Longest answer | One CAN frame: 4 data bytes for a DID |

With `POLL=1`, the board acknowledges bus frames even with the engine off.

## Where the list comes from

```mermaid
sequenceDiagram
    participant B as Board
    participant N as NAS
    Note over B: list kept in NVS, otherwise the one built in
    B->>N: GET /api/poll (If-None-Match)
    alt changed
        N-->>B: 200, list
        Note over B: checked, kept, used from the next request on
    else unchanged
        N-->>B: 304
    end
```

Format: [`docs/nas/board-tables.md`](../docs/nas/board-tables.md#polling-list).
