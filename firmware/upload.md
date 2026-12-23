# Upload to the NAS

`main/auto_net.c`, decisions in `components/tripcore/tripnet.c`.

```mermaid
stateDiagram-v2
    state "Idle" as Idle
    state "Scan" as Scan
    state "Session with the NAS" as Session
    [*] --> Idle
    Idle --> Scan: something to send or ask, every 30 s
    Idle --> Scan: capture just closed
    Scan --> Idle: no known network
    Scan --> Session: strongest known network
    Session --> Idle: all sent, link lost, or failure
    Session --> Idle: capture starts
```

**Never during a capture, nor while the head unit uses the key**: the upload takes the internal memory that the
MediaNav dashboard needs. A request in progress ends first.

## Networks

| Rule | Detail |
|---|---|
| One list | Up to 4 known networks and the phone hotspot, treated alike |
| Always through [Tailscale](tunnel.md) | A known network need not be the NAS's |
| Network that failed | Set aside for 2 min; another one takes over |
| Nothing seen | One probe naming a network, each in turn: an iPhone may answer nothing else |

## A session

Exchange, request by request: [`docs/protocols/board-session.md`](../docs/protocols/board-session.md).

1. Time, polling list, settings. New settings: the board restarts to apply them, without uploading.
2. Archive, oldest sector first, 512 KiB at a time.
3. Image to install, if there is [one](updates.md).

| Event | What the board does |
|---|---|
| NAS returns the same hash | Marks the sectors as sent |
| Compressed chunk refused | Sends the same one raw, and stays raw until the next boot |
| Raw chunk refused | Tries again in 10 min |
| 5 failures in a row | Ends the session |
| Unreadable sector | Skips it (`skipped`): the NAS sees a gap |

## Status

`POST /api/device`, at least at each session and every 30 s while uploading: the only feedback of the board, there is no
console. [Fields](../docs/nas/device-status.md).

| `last_error` | The step that failed |
|---|---|
| `archive: NAS not reached` | Connection |
| `archive: upload cut` | Body not fully sent |
| `archive: no answer after upload` | Answer, 20 s at most |

A crash comes with its call stack, to read with the ELF of the same build:
`xtensa-esp32s3-elf-addr2line -pfiaC -e slcan_bridge.elf <addresses>`.
