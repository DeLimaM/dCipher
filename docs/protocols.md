# Protocols

What travels at each level, from the car's twisted pair to the dashboard API. How the stack fits together is in [`architecture.md`](architecture.md).

Bytes are in hexadecimal. Example values are illustrative unless stated otherwise.

**Contents**: [1. Layers](#1-layers) · [2. CAN](#2-can) · [3. ISO-TP](#3-iso-tp) · [4. OBD-II](#4-obd-ii) · [5. UDS](#5-uds) · [6. Broadcast frames](#6-broadcast-frames) · [7. Passive listening](#7-passive-listening) · [8. slcan](#8-slcan) · [9. candump format](#9-candump-format) · [10. Binary trip](#10-binary-trip-format) · [11. Archive](#11-whole-bus-archive) · [12. USB service](#12-usb-service) · [13. Reception](#13-http-reception) · [14. Dating](#14-dating-a-trip) · [15. API](#15-dashboard-api)

## 1. Layers

```mermaid
flowchart TB
    subgraph APP["Application"]
        A1["Signals: formulas from definitions.yaml"]
    end
    subgraph DIAG["Diagnostics"]
        D1["OBD-II SAE J1979<br/>modes 01, 03, 09"]
        D2["UDS ISO 14229<br/>services 19, 22"]
    end
    subgraph TRANSP["Transport"]
        T1["ISO-TP ISO 15765-2<br/>segmentation"]
    end
    subgraph LINK["Link"]
        L1["CAN 2.0 ISO 11898<br/>11-bit, 500 kbit/s"]
    end
    subgraph PHY["Physical"]
        P1["CAN-H, CAN-L pair<br/>OBD pins 6 and 14"]
    end
    A1 --> D1
    A1 --> D2
    D1 --> T1
    D2 --> T1
    T1 --> L1
    L1 --> P1
    A2["Broadcast frames<br/>no diagnostics nor ISO-TP"] --> L1
```

The full path of a request sent from the laptop goes through the kernel and the bridge:

```mermaid
flowchart LR
    A["IsoTpClient.request<br/>02 01 0C"] -->|"CAN_ISOTP socket"| B["Kernel: can-isotp<br/>padding 55"]
    B -->|"CAN frame"| C["SocketCAN can0"]
    C -->|"slcan line discipline"| D["slcand<br/>/dev/ttyACM0"]
    D -->|"t7E0802010C5555555555"| E["USB-Serial-JTAG"]
    E --> F["slcan_tx_allowed"]
    F --> G["ESP32-S3 TWAI"]
    G --> H["TJA1051<br/>isolated"]
    H --> I(("CAN bus"))
```

## 2. CAN

Standard frame, 11-bit identifier, 8 data bytes at most. The lower the identifier, the higher the frame's priority: diagnostic requests (0x7E0) are among the last served, hence the firmware's transmission retries.

```
SOF | Identifier | RTR | IDE r0 | DLC  | Data        | CRC | ACK | EOF
 1  |  11 bits   |  1  |   2    | 4    | 0 to 8 B    | 16  |  2  |  7
```

| Identifier | Sender | Role |
|---|---|---|
| 7DF | tester | OBD request to every ECU |
| 7E0 to 7E7 | tester | request to one ECU. 7E0: engine |
| 7E8 to 7EF | ECU | response. 7E8: engine |
| 186, 354, 350, 66A… | ECUs | broadcast frames, see [section 6](#6-broadcast-frames) |

## 3. ISO-TP

A diagnostic message can exceed 7 bytes: ISO-TP splits it. The first nibble of each frame gives its type.

```
Single frame      | 0L | D1 D2 D3 D4 D5 D6 D7 |       L = length (1 to 7)
First frame       | 1L LL | D1 D2 D3 D4 D5 D6 |       LLL = total length (12 bits)
Consecutive frame | 2N | D D D D D D D |               N = sequence number (1, 2… F, 0…)
Flow control      | 30 | BS | ST |                     BS = block size, ST = separation time
```

Example: 20-byte response to the VIN request (mode 09, InfoType 02, number masked).

```mermaid
sequenceDiagram
    participant T as Tester 7E0
    participant E as ECU 7E8
    T->>E: 02 09 02 55 55 55 55 55 (single frame)
    E->>T: 10 14 49 02 01 V V V (first frame, 20 bytes)
    T->>E: 30 00 00 55 55 55 55 55 (flow control)
    Note over T,E: BS 0: send everything without waiting for another flow control
    E->>T: 21 V V V V V V V (consecutive 1)
    E->>T: 22 V V V V V V V (consecutive 2)
```

The segmenter is the `can-isotp` kernel module. Flow control is therefore sent by the kernel, and it is the only non-single frame type the firmware guard lets through. First frames and consecutive frames are never sent: no request needs them.

Requests fit in a single frame, padded to 8 bytes with `55` (`definitions.yaml`, `padding`).

## 4. OBD-II

| Mode | Request | Positive response | Use |
|---|---|---|---|
| 01 | `01 PID` (1 to 6 PIDs) | `41 PID data` | current values |
| 03 | `03` | `43 …` | stored faults |
| 09 | `09 InfoType` | `49 InfoType …` | 02 VIN, 04 CALID, 0A ECU name |

The positive response is the service + 0x40.

```mermaid
sequenceDiagram
    participant P as Poller
    participant E as ECU

    Note over P,E: Identification, once
    P->>E: 09 02 (VIN)
    E-->>P: 49 02 01 VIN
    P->>E: 09 04 (CALID)
    E-->>P: 49 04 …
    P->>E: 09 0A (name)
    E-->>P: 49 0A …
    loop Chained masks 00, 20, 40…
        P->>E: 01 base
        E-->>P: 41 base 4-byte mask
    end

    Note over P,E: Loop, 50 ms at least between two requests
    loop For the signal whose deadline is closest
        P->>E: 01 0C (rpm)
        alt Response within 200 ms
            E-->>P: 41 0C 1A F8
            Note over P: answers + 1
        else Silence
            Note over P: miss event
        end
    end
```

Reading a response, signal `rpm`, formula `(A*256+B)/4`:

```
On the bus  : 7E8  04 41 0C 1A F8 AA AA AA
ISO-TP      :      04 → 4-byte single frame
OBD         :         41 0C → response to PID 0C
Data        :               A=1A  B=F8
Value       :      (26 × 256 + 248) / 4 = 1726 rpm
```

Supported PID mask: 4 bytes, one bit per PID starting at `base + 1`, most significant bit first. The last bit announces the next mask. Response read on the car: `06 41 00 88 3B A0 17 AA`.

## 5. UDS

| Service | Request | Positive response |
|---|---|---|
| `22` ReadDataByIdentifier | `22 DID_h DID_l` | `62 DID_h DID_l data` |
| `19` ReadDTCInformation | `19 sub-function …` | `59 …` |
| Refusal | | `7F service NRC` |

```mermaid
sequenceDiagram
    participant C as IsoTpClient
    participant E as ECU

    C->>E: 22 24 01 (boost pressure)
    alt Direct response
        E-->>C: 62 24 01 A B
    else Busy
        E-->>C: 7F 22 78 (response pending)
        Note over C: timeout raised to 5 s (P2*)
        E-->>C: 62 24 01 A B
    else Refusal
        E-->>C: 7F 22 31 (out of range)
        Note over C: refused event, signal removed after 3 refusals
    else Service missing
        E-->>C: 7F 22 11
        Note over C: inventory stopped
    end
```

| NRC | Meaning | Reaction |
|---|---|---|
| 11 | service not supported | UDS sweep stopped. Firmware: no more polling until the next trip |
| 31 | request out of range | signal dropped at the 3rd refusal |
| 78 | response pending | wait up to 5 s |

The whitelist decides before any frame goes out:

```mermaid
flowchart TB
    R["Request"] --> E{"Empty or more<br/>than 7 bytes?"}
    E -->|yes| NO["ForbiddenRequest"]
    E -->|no| S{"Service in<br/>01, 03, 09, 19, 22?"}
    S -->|no| NO
    S -->|"01"| A{"1 to 6 PIDs?"}
    S -->|"03"| B{"No parameter?"}
    S -->|"09"| C{"A single InfoType?"}
    S -->|"22"| D{"2-byte<br/>identifiers?"}
    S -->|"19"| F{"Sub-function<br/>present?"}
    A -->|yes| OK["Sent"]
    B -->|yes| OK
    C -->|yes| OK
    D -->|yes| OK
    F -->|yes| OK
    A -->|no| NO
    B -->|no| NO
    C -->|no| NO
    D -->|no| NO
    F -->|no| NO
```

Explicitly refused, among others: `04` clearing OBD faults, `10`, `11`, `14`, `27`, `2E`, `2F`, `31`, `34`, `3E`.

## 6. Broadcast frames

No request: the ECUs send them continuously, so they remain readable in listen-only mode.

| Id | Signal | Formula | Rate kept |
|---|---|---|---|
| 186 | `rpm_can` | `(A*256+B)/8` | `min_period` |
| 186 | `torque_can` | `(C*16+(D>>4)-800)*0.5` | `min_period` |
| 186 | `pedal_pct` | `F*0.4` | 0.1 s |
| 354 | `speed_can` | `(A*256+B)*0.01` | `min_period` |
| 5DA | `coolant_can` | `A-40` | on change |
| 3B7 | `ambient_can` | `A-40` | on change |
| 5DE | `eco_mode` | `H & 3` (1 eco, 2 normal) | on change |
| 66A | `fuel_counter` | `D`, modulo 256 | on change |
| 646 | `trip_l100`, `trip_km`, `trip_fuel_l` | see `definitions.yaml` | on change |
| 5D7 | `odometer` | 28 bits, 0.01 km | on change |
| 350 | `vehicle_minutes` | `(B<<16)\|(C<<8)\|D` | 30 s on the board |
| 090, 0C6, 186, 18A, 1B0, 1F6, 217, 242, 29A, 29C, 350, 41D, 4AC, 4F8, 55D, 5DA, 5DE, 646, 648, 653, 65C, 66A, 6FB | 62 signals (steering, wheel speeds, battery and alternator, fuel in tank, clutch, gears, doors, lights, A/C, eco scores…) | Renault's CAN-V list, the reference for positions, scales and states: no status once the car fills the field (39 signals); `unseen` until a session shows the field taking two valid values (16: doors, locks, lights, defrost, A/C, fan, washer), lifted by the dashboard; `unverified` when the label or the value range is in doubt (7: low fuel, litres in tank, eco scores, rear wiper) | `min_period` |

Positions, scales and state codes of the last group come from Renault's CAN-V message list for the T4 env A
architecture (DDT database, `canv_t4enva09`); the state codes are in each signal's unit.

Source of truth: the `broadcast` section of `definitions.yaml`. The board keeps the whole bus; the NAS decodes these
frames, at most one sample per `min_period`.

## 7. Passive listening

The recorder does not use the responses received by the poller: it listens to the bus and reassembles ISO-TP itself with `PassiveIsoTp`. That is what makes it possible to interpret a capture without having transmitted, and to recompute later.

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Idle: 0L single frame, message complete
    Idle --> InProgress: 1L first frame, stores the length
    InProgress --> InProgress: 2N, expected number
    InProgress --> Idle: length reached, message complete
    InProgress --> Idle: 2N, wrong number, counted as an error
    InProgress --> InProgress: 1L, new message, replaces
    Idle --> Idle: 3x flow control, ignored
```

## 8. slcan

Lawicel text protocol, every command ends with `\r`, over the board's USB or the WiCAN's TCP. Main commands:

| Command | Effect | Response |
|---|---|---|
| `S6` | 500 kbit/s, **the only speed accepted** | `\r` |
| `O` | opens for transmit and receive | `\r` |
| `L` | opens listen-only | `\r` |
| `C` | closes, idempotent | `\r` |
| `tIIILDD…` | sends an 11-bit frame | `z\r`, or BELL if refused |
| `TIIIIIIIILDD…` | sends a 29-bit frame: always refused by the guard | BELL |
| `V` | version | `V0100\r` |
| `N` | serial number | `NVECU\r` |
| `F` | status flags | `Fxx\r` |
| `Z0`, `Z1` | timestamps | `\r` |
| `X…` | service, channel closed only ([section 12](#12-usb-service)) | |

Received frame, without timestamp: `t7E8804410C1AF8AAAAAA\r` means id `7E8`, length `8`, then 8 bytes.

```mermaid
sequenceDiagram
    participant L as bridge.sh + slcand
    participant F as Firmware
    participant B as CAN bus

    L->>F: S6
    F-->>L: accepted
    alt Listen-only, default
        L->>F: L
        F->>B: TWAI opened without a TX pin
    else --normal
        L->>F: O
        F->>B: TWAI opened for transmit
    end
    B->>F: frames
    F-->>L: t186…, t7E8…, in blocks
    L->>F: t7E0802010C5555555555
    alt Accepted by slcan_tx_allowed
        F->>B: frame, 16 attempts at most
        F-->>L: z
    else Refused
        F-->>L: BELL
    end
    L->>F: C
    F-->>L: closed, GPIO15 at recessive level
```

Firmware transmit guard (`slcan_tx_allowed`):

```mermaid
flowchart TB
    F["Frame to send"] --> A{"29-bit, RTR<br/>or DLC 0?"}
    A -->|yes| NO["BELL"]
    A -->|no| B{"Id 7DF<br/>or 7E0 to 7E7?"}
    B -->|no| NO
    B -->|yes| C{"PCI nibble"}
    C -->|"3: flow control"| OK["Sent"]
    C -->|"1, 2 or other"| NO
    C -->|"0: single frame"| D{"Length 1 to 7,<br/>fits in the DLC?"}
    D -->|no| NO
    D -->|yes| E{"Service in<br/>01, 03, 09, 19, 22?"}
    E -->|no| NO
    E -->|yes| OK
```

## 9. candump format

`.log` file: one frame per line, read back by `canplayer`.

```
(1762608148.123456) can0 7E8#04410C1AF8AAAAAA
 └ epoch, s           │   │   └ data
                      │   └ identifier: 3 digits, 8 for 29-bit
                      └ interface
```

## 10. Binary trip format

Format of a board capture: written by `firmware/components/tripcore`, read by `infrastructure/tripformat/`. **Both must change
together.** Little-endian.

Header, 40 bytes:

```
Offset  Size  Field
 0       4    signature "ETRP"
 4       1    version, currently 1
 5       1    mode: 0 listen, 1 polling
 6       2    reserved
 8       4    boot_id
12       4    capture number since boot
16       8    uptime at start, in ms
24      16    firmware version, ASCII padded with 0
```

Then records. The delay is the time elapsed since the previous record:

```
Frame  | varint delay | u16 word: dlc << 11 | id (bit 15 = 0) | data, dlc bytes
Event  | varint delay | u16 word: 0x8000 | type               | u8 length | content
```

The varint holds 7 bits per byte, most significant bit set to 1 if more bytes follow.

| Type | Event | Content |
|---|---|---|
| 1 | `rx_overrun` | frames lost |
| 2 | `bus_off` | |
| 3 | `signal_dropped` | service, identifier |
| 4 | `ring_overwrite` | sectors overwritten (read, no longer written by the board) |
| 5 | `time_anchor` | u64, ms since 1970 |
| 6 | `archive_gap` | u32, records lost for lack of buffer, at the head of a capture chunk |
| 7 | `poll_paused` | service, identifier: a request that had answered left 5 requests in a row without an answer |
| 8 | `poll_resumed` | service, identifier, u16: it answered again, after that many requests without an answer |
| 9 | `poll_unsent` | service, identifier: the board's CAN driver refused the request, the first of a row |
| 10 | `poll_sent_again` | service, identifier, u16: the driver took this request, after refusing that many |

In the polling events the identifier takes two bytes, most significant first (a PID: `00`, then the PID); the u16
are little-endian. A reader that does not know a type keeps it as `event_<type>`.

A power cut can truncate the last record. What precedes it stays readable and the capture is marked truncated.

## 11. Whole-bus archive

Code: `firmware/components/tripcore/tcarchive.c` (board), `infrastructure/archive/` (NAS). Ring of 4,096-byte sectors written
one after another, no file system: WiCAN microSD from block 2048, otherwise the internal memory's `trips` partition
(12.5 MB) from its third sector. Each capture is stored there in the section 10 format, cut into sectors.

Sector header, 32 bytes:

```
Offset  Size  Field
 0       4    signature "DCAR"
 4       4    archive identifier, drawn at formatting
 8       4    sector number, increasing forever
12       4    capture number
16       2    payload length, 4,064 at most
18       1    flags, bit 0: first sector of a capture or of a capture chunk
19       1    0
20       4    CRC32 of the first 20 bytes then the data
24       8    FF
32    4064    data, padded with 0
```

Checkpoint, two alternating copies (microSD blocks 0 and 1, the internal partition's first two sectors), the most
recent valid one wins: signature "DCSB", version 1, identifier, number of sectors, generation, head, next number, first
number not confirmed by the NAS, overwritten sectors, CRC32. On mount, only the sectors written after the last
checkpoint are reread.

```mermaid
stateDiagram-v2
    [*] --> Written: sector full, or capture closed
    Written --> Sent: NAS confirms (PUT /api/archive, next beyond)
    Written --> Overwritten: ring full, oldest unsent, counted
    Sent --> Written: head came back here
    Overwritten --> Written
```

## 12. USB service

Bridge mode, CAN channel **closed**: BELL otherwise. These commands have no path to the bus, and no capture goes over
USB.

| Command | Response |
|---|---|
| `XI` | `XI firmware list storage waiting sectors overwritten errors`; storage `sd`, `flash` or `none` (nothing is kept); `list`: polling list version |
| `XD` | WiCAN microSD (`firmware/microsd.md`): `XD ready detect MB card sectors next first_unsent overwritten reread new`, or `XD absent detect`, `XD failed detect` |
| `XT erase` | microSD capacity check, **erases the archive**: `XT ok positions 0 MB`, `XT bad positions fake MB` (-1: write refused) |
| `XV`, `XS`, `XO` | WiCAN sleep (`firmware/sleep.md`) |
| other | `XE unknown`; error: `XE reason` |

On the laptop: `dcipher board status`, `sd`, `sd-check --erase` (`board/usb.py`).

## 13. HTTP reception

`ingest` service, port 30131, plain HTTP inside the tunnel. Checks and refusals:
[`nas/http-request.md`](nas/http-request.md).

| Method, route | Sends | Receives | Detail |
|---|---|---|---|
| `GET /api/health` | no token needed | `ok`, `build`, `now_ms`, `archive_deflate`, `clock_offset_s` | the board's only clock; `archive_deflate`: chunks may come compressed |
| `PUT /api/archive` | `card`, `first`, `count`, `sha256`, optional `boot`, `uptime_ms` and `enc=deflate`; `count` sectors of 4 KiB, 256 at most, raw or in one zlib stream (`enc=deflate`); `sha256` of the raw sectors | `sha256`, `next`, `stored`, `duplicate`, `gaps` | [`reception.md`](reception.md) |
| `POST /api/device` | JSON status, 8 KiB at most | `ok`, `wakes_ack` | [fields](nas/device-status.md), [use](board-status.md) |
| `GET /api/poll` | `format`: `json` or `text` | what to ask the car | [`board-tables.md`](nas/board-tables.md) |
| `GET /api/decode` | `format`: `json` or `text` | how to decode the MediaNav dashboard | [`board-tables.md`](nas/board-tables.md) |
| `GET /api/config` | `format=text` | board settings | [`board-settings.md`](nas/board-settings.md) |
| `GET /api/firmware` | `format=text` | manifest of the image | [`firmware-update.md`](nas/firmware-update.md) |
| `GET /api/firmware/image` | | the image | [`firmware-update.md`](nas/firmware-update.md) |

| Code | Meaning |
|---|---|
| 304 | `If-None-Match` names what the NAS would send (`poll`, `decode`, `config`) |
| 400, 411, 413 | Parameter or format (compressed body broken, or not `count` sectors once inflated); length missing; too large |
| 401, 403, 404, 405 | Token; client address; unknown route, or nothing published; method |
| 422 | Sector or hash wrong: nothing written |
| 503 | The NAS refuses to serve a content the board could not hold |

### A connection of the board

`link_session`, `firmware/main/auto_net.c`: over known Wi-Fi as over the phone hotspot, always through Tailscale.

```mermaid
sequenceDiagram
    participant C as Board
    participant N as ingest

    C->>C: strongest visible network of the list, phone hotspot included (unless set aside after a failed session)
    C->>C: Tailscale tunnel to the NAS
    C->>N: GET /api/health
    N-->>C: now_ms
    C->>C: time known for this boot: anchor in the captures that have it
    C->>N: GET /api/poll?format=text (If-None-Match)
    alt List changed
        N-->>C: 200, text list
        C->>C: check, keep in NVS, swap in between two requests
    else Unchanged
        N-->>C: 304
    end
    C->>N: GET /api/config?format=text (If-None-Match)
    alt Settings changed
        N-->>C: 200, text settings
        C->>C: check, keep in NVS
    else Unchanged or no settings
        N-->>C: 304 or 404
    end
    opt Settings kept but not in use
        C->>C: restart to apply them (no upload in this connection)
    end
    loop While the link holds, sectors remain and no capture runs
        C->>N: POST /api/device every 30 s (state uploading, upload_done, upload_total)
        C->>C: reads up to 128 sectors (512 KiB), from the oldest unconfirmed, SHA-256, compressed if the NAS offers it
        C->>N: PUT /api/archive?card&first&count&sha256&boot&uptime_ms[&enc=deflate]
        N->>N: checks each sector (CRC, identifier, consecutive numbers), then writes
        alt Accepted or already received
            N-->>C: 200, same sha256, next
            C->>C: marks as sent up to first + count
        else Refused
            N-->>C: 422
            Note over C: nothing marked, new attempt in 10 min
        end
    end
    C->>N: POST /api/device (final status)
```

The board only marks as sent if the response contains its hash and a `next` at least equal to the last sector sent. A
lost acknowledgement causes at worst a resend, which the NAS recognises (`duplicate`).

### Raw bus to the MediaNav key

The WiCAN serves the MediaNav's USB key itself, on its native USB
(`firmware/main/medianav_key.c`, the key's code in `medianav/key/`): every frame the recorder receives, unfiltered,
goes into packets of the buslink format (`firmware/components/buslink/include/buslink.h`), handed straight to the
key's queue; the key counts them (lost packets and frames) and decodes their frames for the dashboard. A packet
(`DCB2`, at most 1,470 bytes, about 120 frames of 8 bytes) carries its number among the packets handed over, the number of its first frame among the frames received since boot, a time base and the frames with
their offset in milliseconds; it leaves when full or 25 ms after its first frame. The recorder never waits for the
key: a packet its queue (32 packets) cannot take is lost for the key alone. While the head unit uses the key
(configured by a host and not suspended: `tu_key_in_use`, `firmware/components/tripcore/include/tripusb.h`) the board
neither scans for a network nor uploads: the upload's internal RAM low must not overlap the dashboard. Status field
`key` (sent only while no host uses the key, like any request to the NAS): `mounts` and `suspends` (USB events of this
boot); `reads` of the record, `late` (intervals over
500 ms between two reads) and `interval_max_ms`; `saves` of the probe (the dashboard's log read again) and `save_max_ms`; `packets` received,
`lost_packets`, `queue_full`; `frames` decoded, `records` written, `formula_errors`, `selftest_bad` (formatting and
reading cases that differ from the laptop's), `stack_free` (bytes of the decoding task's stack never used);
`psram_free` and `psram_min` (PSRAM left now and at its lowest since boot, the key taking about 2.6 MB of it).

## 14. Dating a trip

Sources, from the most reliable to the least, and rules: [`nas/dating.md`](nas/dating.md).

## 15. Dashboard API

`dash` service, port 30130 (NAS) or 8765 (laptop).

| Method, route | Response |
|---|---|
| `GET /` and UI files | page, scripts, styles |
| `GET /api/sessions` | trips (`incomplete`: no recorded end yet), catalogue of signals and measurements |
| `GET /api/session/id/data` | measurements reduced to 20,000 points per signal |
| `GET /api/session/id/stats?from=&to=` | indicators, phases (`[offset_s, length_s, phase]`), histograms and speed per 5 km/h, measurement ranges with their shape and extreme instants, engine map, g-g cells and 95 % radius |
| `GET /api/session/id/events` | events, achieved rates |
| `GET /api/overall` | every complete trip added up: totals, bands, speed per 5 km/h, engine map, ranges with percentiles and shape, extremes and their trip, one line per trip |
| `GET /api/board` | board status, NAS only |
| `POST`, `DELETE` (any route) | 405: read-only server |

How a trip is answered: [`nas/open-a-trip.md`](nas/open-a-trip.md); cache and 304: [`nas/http-request.md`](nas/http-request.md).
