# Trip formats

## Binary: `.bin` and archive

Written by `components/tripcore/tripcore.c`, read by `infrastructure/tripformat.py`: **both change together**.
Little-endian.

```mermaid
flowchart LR
    H["Header<br/>40 bytes"] --> R1["Frame"] --> R2["Frame"] --> R3["Event"] --> R4["Frame"] --> E["..."]
```

| Offset | Size | Header field |
|---|---|---|
| 0 | 4 | `ETRP` |
| 4 | 1 | Version: 1 |
| 5 | 1 | Mode: 0 listen, 1 polling |
| 8 | 4 | `boot_id` |
| 12 | 4 | Number of the capture since boot |
| 16 | 8 | Uptime at the start, ms |
| 24 | 16 | Firmware version, ASCII, padded with 0 |

| Record | 1 | 2 | 3 |
|---|---|---|---|
| Frame | Delay | u16: `dlc << 11`, identifier | Data |
| Event | Delay | u16: `0x8000`, type | u8 length, content |

The delay counts the ms since the previous record, as a varint: 7 bits per byte, top bit set if more follow. A capture
cut by a power loss reads up to the last whole record.

## Events

| Type | Event | Content |
|---|---|---|
| 1 | `rx_overrun` | Frames lost |
| 2 | `bus_off` | |
| 3 | `signal_dropped` | Request removed for the trip |
| 4 | `ring_overwrite` | Old files only |
| 5 | `time_anchor` | u64, ms since 1970 |
| 6 | `archive_gap` | u32, records lost, at the head of a chunk |
| 7, 8 | `poll_paused`, `poll_resumed` | Request; 8 adds u16, requests left without an answer |
| 9, 10 | `poll_unsent`, `poll_sent_again` | Request refused by the CAN driver; 10 adds u16, how many |
| 11 | `stop_start` | u8: 1 [button pressed](../../firmware/stop-start.md), 2 function off, 3 no effect, 4 refused by the CAN driver |
| 12 | `screen_log` | A piece of the log of the program on the head unit, cut anywhere |
| 13 | `screen` | u8, what the head unit does with the key: 1 mounted, 2 unmounted, 3 suspended, 4 resumed, 5 the program reads the values, 6 it stopped |

The log is taken from the key as the program writes it; while nothing is recorded, it waits there for the next capture.
12 stays in the recording: the `.trip` file does not hold it. `dcipher screenlog FILE.bin` prints 12 and 13 as text.

A request is its service (u8), then its identifier on two bytes, most significant first. What they mean:
[`firmware/polling.md`](../../firmware/polling.md). An unknown type reads as `event_<type>`.

## candump

The `.log` file, one frame per line, replayed by `canplayer`: time, interface, identifier, `#`, data. An event is a line
of comment, which the CAN tools skip: time, type, content.

```
(1762608148.123456) can0 7E8#04410C1AF8AAAAAA
# (1762608149.000000) miss 01_0C
```
