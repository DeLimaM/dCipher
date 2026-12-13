# Protocols

What travels at each level, from the car's twisted pair to the dashboard API. How the stack fits together is in [`architecture.md`](architecture.md).

Bytes are in hexadecimal. Example values are illustrative unless stated otherwise.

**Contents**: [1. Layers](#1-layers) · [2. CAN](#2-can) · [3. ISO-TP](#3-iso-tp) · [4. OBD-II](#4-obd-ii) · [5. UDS](#5-uds) · [6. Broadcast frames](#6-broadcast-frames) · [7. Passive listening](#7-passive-listening) · [8. slcan](#8-slcan) · [9. candump format](#9-candump-format) · [10. Binary trip](#10-binary-trip-format) · [11. Archive](#11-whole-bus-archive) · [12. USB service](#12-usb-service) · [13. Reception](#13-http-reception) · [14. Dating](#14-dating-a-trip) · [15. Sync](#15-laptop--nas-sync) · [16. API](#16-dashboard-api)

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

Format of a board capture: written by `firmware/components/tripcore`, read by `core/tripfile.py`. **Both must change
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

Code: `firmware/components/tripcore/tcarchive.c` (board), `core/archive.py` (NAS). Ring of 4,096-byte sectors written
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

On the laptop: `dcipher board status`, `sd`, `sd-check --erase` (`sync/board.py`).

## 13. HTTP reception

`ingest` service, port 30131. Plain HTTP, `Authorization: Bearer …` token. Two tokens, each opening only its own
routes: `board` (`--token-file`) and `laptop` (`--laptop-token-file`, `SYNC_TOKEN` on the laptop). Checks, in order:
source address (`--allow-from`, 403), method (405 with `Allow`), route (404), token (401).

| Method, route | Token | Body or parameters | Response |
|---|---|---|---|
| `GET /api/health` | no | | `ok`, `build`, `now_ms`, `clock_offset_s` |
| `PUT /api/archive` | board | whole-bus archive: `card`, `first`, `count`, `sha256`, `boot` and `uptime_ms` (optional, for dating), `count` raw 4 KiB sectors, 1 MiB at most | `sha256`, `next` (next expected sector), `stored`, `duplicate`, `gaps`; 422: sector refused |
| `POST /api/device` | board | JSON status, 8 KiB at most (`reset`, `crash`: boot reason, crash, `sleep_scheduled` after the wake-up every 6 h asleep; `phase`: what the board is doing, the state of its state machine (`tst_name`, `tripstate.c`), not to be confused with the upload's `state`; `sleep`: report of the sleep the board woke from, `reason` 1 voltage, 2 bus, 3 scheduled; `config`: etags of the settings `applied` and `stored`; `poll`: requests the CAN driver took, `answers`, `timeouts`, `refused` (negative responses), `unsent` (requests the driver refused), `pauses` (requests that had answered put on pause), since the boot; `heap`: internal RAM, see below; `cpu`: CPU load, see below; `ssid`: name of the network of the connection, known Wi-Fi and hotspot alike; `key`: the MediaNav key, see below); new `boot`: line appended to `status/boots.jsonl`; `heap`: line appended to `status/heap.jsonl` | `ok` |
| `GET /api/sessions` | laptop | | `files`: name, size, date |
| `GET /api/poll` | board | `format`: `json` (default) or `text` (read by the board); `If-None-Match` (optional): `etag` of the list held | polling list, `ETag` header; 304: unchanged; 400: unknown format; 503: list refused by the NAS |
| `GET /api/decode` | board | `format`: `json` (default) or `text` (read by the board); `If-None-Match` (optional): `etag` of the table held | decoding table of the MediaNav dashboard, `ETag` header; 304: unchanged; 400: unknown format; 503: table refused by the NAS |
| `GET /api/config` | board | `format=text` (required); `If-None-Match` (optional): `etag` of the settings held | board settings, `ETag` header; 304: unchanged; 400: other format; 404: no settings file; 503: settings refused by the NAS |
| `GET /api/firmware` | board | `format=text` (required) | manifest of the published firmware image; 400: other format; 404: nothing published; 503: file that is not an ESP32 application image |
| `GET /api/firmware/image` | board | | the image itself (`application/octet-stream`); 404, 503: as above |
| `PUT /api/session-file/name` | laptop | `sha256`, `mtime_ns`, 8 GiB at most | `sha256`, `outcome` |
| `GET /api/session-file/name` | laptop | | file, `X-Content-SHA256`, `X-Mtime-Ns` |
| `HEAD /api/session-file/name` | laptop | `prefix_size`, `prefix_sha256`: start of the laptop's copy | 200: the file starts with these bytes; 409: no; never a body |

`PUT /api/archive` answers once the sectors are written and synced to disk; cutting them into trips, which can decode or
rewrite a whole trip, runs afterwards on the service's cutting thread, in arrival order. Every response except the streamed
ones (`GET /api/session-file`) leaves in a single write, with `TCP_NODELAY`.

Error codes: 400 parameter, 401 token, 403 source address, 404 unknown, 405 method, 409 different file already present, 411 length missing, 413 too large, 422 wrong hash. Errors are JSON: `{"error": "…"}`.

**Polling list** (`GET /api/poll`, `core/pollplan.py`): the board's read requests, derived from `definitions.yaml`, so
they can change without flashing. A signal marked `poll: false` stays in the definitions, to decode the answers older
trips carry, and is not requested: what the bus gives (fuel counter, battery voltage) is never asked. Each request goes through the whitelist again; the board keeps its own, fixed in the
firmware, and checks each received line again. The NAS refuses to serve (503) a list the board could not hold: more
than 48 requests, interval under 50 ms, period beyond 65,535 ms, a service other than 0x01 or 0x22, responses outside
0x7E8-0x7EF, engine condition missing, a version that is not a word of 23 characters at most, text form beyond
4,096 bytes.

```json
{
  "version": "2026-11-11.1", "defs_sha256": "…", "etag": "d6a0c2ccf70a2934",
  "ecu": {"tx_id": 2016, "rx_id": 2024, "padding": 85},
  "min_interval_ms": 50, "timeout_ms": 200,
  "engine": {"can_id": 390, "first_byte": 0, "bytes": 2, "min_raw": 2400},
  "requests": [{"name": "rpm", "service": 1, "ident": 12, "period_ms": 500}, …]
}
```

`engine`: the board only polls with the engine running, i.e. when the big-endian integer of `bytes` bytes read from
`first_byte` in frame `can_id` is at least `min_raw`. `etag` only depends on the content served: a comment changed in
`definitions.yaml` does not make the board reload.

Text form (`?format=text`), read by `tc_poll_plan_parse` (`firmware/components/tripcore/include/tripcore.h`) and kept
in NVS by the board; identifiers in hexadecimal without prefix, durations and thresholds in decimal:

```
dcipher-poll 1
etag d6a0c2ccf70a2934
version 2026-11-11.1
ecu 7E0 7E8 55
timing 50 200
engine 186 0 2 2400
req 01 0C 500
req 22 2401 1000
end 2
```

**Decoding table** (`GET /api/decode`, `core/livetable.py`): what the board needs to decode the values of the MediaNav
dashboard with the NAS decoder's meaning, so that a formula or a source can change without flashing. The values are the
keys of `medianav/src/values.h`; each one is a measure of the catalogue (`viewer/measures.py`) chosen in
`viewer/livekeys.py`, or a raw signal; a source that needs a signal not polled is left out. The table holds the
signals they need (polled, broadcast, derived, with their formulas in postfix form, and the fuel counter flow) and, per
value, its decimals, its cap and its sources in order, each with factor, offset, `valid` and `skip` raw values. A
source keeps its last raw value that passes its filter; the first source that has one gives the value, a value that is
not finite giving way to the next.

The counter flow (`Flow`, two lines `rate` and `per`) is the NAS dashboard's (`CounterFlow`, `viewer/timeseries.py`)
computed live: the counter's steps over the last 2 s divided by the span covered, at most once a second, then that
rate over the mean speed of the same span, NaN (no value) below 5 km/h. The NAS dates a point at the middle of its
window and averages the speed around it; the board gives the same rate at the end of the window, and the same
consumption once the window spans its full 2 s. With the counter still for 2 s (fuel cut-off, engine stopped) the rate
drops to 0 on the next frame. The mean speed is summed as CPython 3.12 sums floats, so that both agree to the bit. `firmware/tools/gen_tables.py` generates the same table as a fallback header (`live_table.h`); the
C core (`firmware/components/livecore/`) reads it in the MediaNav key, which builds that header in
(`medianav/key/README.md`); the key runs in the WiCAN, so a change of the table means an update of its image. The NAS
refuses to serve (503) a table the board could not hold (limits in `firmware/components/livecore/include/livecore.h`:
160 signals, 2,048 formula tokens, 384 constants, 28 values with keys of 19 characters at most, 4 sources, 8
filtered values per list) or a source missing from `definitions.yaml`. `etag` only depends on the content served.

Text form (`?format=text`), read by `live_table_parse` (`livecore.h`), which gives the exact grammar; numbers as
Python writes them, so that the board reads back the same doubles:

```
dcipher-decode 1
etag 4aad2c9d8bf17b12
version 2026-11-22.3
signals 6
sig map_kpa 01 0B 1 A 10 *
sig baro_kpa 01 33 1 A
sig boost_mbar 22 2401 2 A 256 * B +
bc coolant_can 5DA 1 0.0 A 40 -
der boost_kpa 2 0 1 #0 #1 -
der boost_rel_bar 2 1 2 #2 1000 / #1 100 / -
out coolant_can 0 - 1 3 1.0 0.0 0 1 215
out boost_rel_bar 2 - 2 5 1.0 0.0 0 0 4 0.01 0.0 0 0
end 2
```

Here the coolant temperature drops the raw 215 (the frame's 0xFF), and the boost comes from the derived
`boost_rel_bar`, then from `boost_kpa` × 0.01 while the first has no value.

`out <key> <digits> <cap or -> <sources>`, then per source `<signal index> <factor> <offset> <count> <valid>...
<count> <skip>...`. The flow: `rate <name> <counter index> <modulo> <max step> <window> <min span> <emit every> <gap>
<restart>` and `per <name> <rate index> <speed index> <factor> <scale> <min speed>`, after the other signals. The core also formats the values into a text packet (format in `livecore.h`).

**Firmware update over the air** (`GET /api/firmware`, `core/firmware.py`; board: `firmware/main/ota.c`). Source:
`<root>/firmware/dcipher.bin`, put there by `firmware/publish.sh`, read again when its date or size changes. Manifest
(`tripota.h`), version taken from the image's `esp_app_desc_t`:

```text
dcipher-firmware 1
version auto-27-wican
size 1249280
sha256 <64 lowercase hex>
end
```

The board asks over any network, phone hotspot included, with nothing left to send and no capture, and installs when the version differs
from the running one and from the one the bootloader rolled back, and the image fits a slot. It checks size and SHA-256
as the image arrives, then the RSA-3072 signature (`esp_ota_end`): the NAS can offer an image, never make the board run
one that is not signed with the key of the running firmware. A capture (or the head unit using the MediaNav key) that appears during the
download stops it (asked again at the next connection). The new image restarts the board once no capture runs (`reset`: `update`) and
confirms itself on the first answer of the NAS that accepts its token (`POST /api/device` or `GET /api/config`
200 or 304, or an archive acknowledgement); any restart before that rolls it back, the bridge mode included (it never
talks to the NAS). A status follows each check, so `ota.last` gives its outcome. Status fields: `ota.pending`,
`ota.offered`, `ota.rejected`, `ota.last`.

The same decision runs, without downloading, when a session opens (`ota.offered`: an image waits to
be installed, `ota.last`: `install`): sleep then waits for it while the link holds, 10 min at most beyond the usual
delay (`firmware/sleep.md`). Archive sectors left to send hold sleep back the same way, within the same limit, over
any link, the phone hotspot included, and between two sessions once a known network was found since the capture
closed, so that a failed session is followed by a second attempt.

**Board settings** (`GET /api/config`, `core/boardconfig.py`): what may change without flashing, beyond the polling
list. Source: the file given by `dcipher ingest --board-config` (on the NAS, `config/board.env`), in the format of the
laptop's `board.env` (`firmware/tools/provision.py`), read again when its date or size changes. The board keeps the
text in NVS and applies it at boot, on top of its provisioned bootstrap: once received, over any network, the board
restarts to apply it as soon as no capture runs. `etag`: hash of the
content keyed with the ingest token (it shows on the dashboard):

| Key in the file | Board side |
|---|---|
| `WIFI_SSID` / `WIFI_PASS`, `WIFI_SSID_1` to `_3` / `WIFI_PASS_n` | known networks added after the provisioned ones, four in all; a provisioned name is never replaced |
| `HOTSPOT_SSID`, `HOTSPOT_PASS`, `TS_AUTHKEY`, `TS_URL` (all four or none) | replace the provisioned hotspot and Tailscale settings |
| `POLL` | `0` turns polling off; `1` keeps it only if the provisioning allowed it: the NAS never turns transmission on |
| `MEDIANAV_MAC`, `MEDIANAV_SECRET` (both or none) | a MediaNav key reached over ESP-NOW, used by no image of this repository (the firmware serves the key itself and ignores it): the key's station MAC (`aa:bb:cc:dd:ee:ff`) and 32 bytes in hexadecimal, ESP-NOW's primary master key then the key's local master key |
| `INGEST_URL`, `INGEST_TOKEN`, `BENCH`; `SYNC_URL`, `SYNC_TOKEN` | ignored: provisioning only, so a mistake on the NAS cannot cut the board off from it; laptop only |

Unknown keys, a key given twice, a lone SSID or password, an SSID over 32 bytes, a password outside 8 to 64 bytes, a
`TS_URL` other than `http://`, a malformed MAC or secret, or a text form beyond 2,048 bytes: refused (503, error naming the key, never its value).
The whitelist, the bit rate and the polling bounds stay compiled into the firmware: no setting reaches them. The
response holds the Wi-Fi passwords, the Tailscale key and the MediaNav secret: served only behind the token, no JSON
form, never logged.
It travels inside the WireGuard tunnel, over a known Wi-Fi as over the hotspot: a board without Tailscale settings
never connects.

Text form, read by `tcfg_parse` (`firmware/components/tripcore/include/tripconf.h`); strings in hexadecimal (an SSID
or a password may hold spaces or any byte), `MEDIANAV_MAC` and `MEDIANAV_SECRET` as `medianav <MAC> <secret>` in
hexadecimal (ignored by the firmware, as any unknown line), `end` gives
the number of `wifi` lines:

```
dcipher-config 1
etag 4857ea1a65bf018b
wifi 486f6d65 70617373776f726431
hotspot 6950686f6e65206465204d 686f7473706f742d70617373
tailnet 687474703a2f2f3130302e39392e38392e35363a3330313331 74736b65792d617574682d616263
poll 1
end 1
```

A board connection (`link_session`, `firmware/main/auto_net.c`), over known Wi-Fi as over the phone hotspot, both
through Tailscale (the NAS at its tailnet address):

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
        C->>C: reads up to 16 sectors through the tunnel, from the oldest unconfirmed, SHA-256
        C->>N: PUT /api/archive?card&first&count&sha256&boot&uptime_ms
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

**Raw bus to the MediaNav key.** The WiCAN serves the MediaNav's USB key itself, on its native USB
(`firmware/main/medianav_key.c`, the key's code in `medianav/key/`): every frame the recorder receives, unfiltered,
goes into packets of the buslink format (`firmware/components/buslink/include/buslink.h`), handed straight to the
key's queue; the key counts them (lost packets and frames) and decodes their frames for the dashboard. A packet
(`DCB2`, at most 1,470 bytes, about 120 frames of 8 bytes) carries its number among the packets handed over, the number of its first frame among the frames received since boot, a time base and the frames with
their offset in milliseconds; it leaves when full or 100 ms after its first frame. The recorder never waits for the
key: a packet its queue (8 packets) cannot take is lost for the key alone. While the head unit uses the key
(configured by a host and not suspended: `tu_key_in_use`, `firmware/components/tripcore/include/tripusb.h`) the board
neither scans for a network nor uploads: the upload's internal RAM low must not overlap the dashboard. Status field
`key` (sent only while no host uses the key, like any request to the NAS): `mounts` and `suspends` (USB events of this
boot); `reads` of the record, `late` (intervals over
500 ms between two reads) and `interval_max_ms`; `saves` of the probe (the dashboard's log read again) and `save_max_ms`; `packets` received,
`lost_packets`, `queue_full`; `frames` decoded, `records` written, `formula_errors`, `selftest_bad` (formatting and
reading cases that differ from the laptop's), `stack_free` (bytes of the decoding task's stack never used);
`psram_free` and `psram_min` (PSRAM left now and at its lowest since boot, the key taking about 2.6 MB of it).

**Internal RAM report** (status field `heap`, `firmware/components/tripcore/include/tripheap.h`), in bytes:
`internal_free` now; `internal_min`, lowest since boot; `largest`, largest free internal block now; `link_min`, lowest
since the connection in progress started (Wi-Fi association to disconnection); `last_link_min`, lowest of the previous
connection, whole; `refused`, allocations the allocator could not satisfy since boot, with `refused_size`,
`refused_caps` (`MALLOC_CAP_*` flags) and `refused_in` (allocator function) for the last one. Each minimum adds up
the lowest point of every heap region, possibly reached at different moments: a floor. When internal RAM runs out,
ordinary `malloc` calls fall back to PSRAM, so a minimum near zero does not mean an allocation failed; `refused` does.

**CPU load report** (status field `cpu`, `firmware/components/tripcore/include/tripcpu.h`), since boot, read once a
second: `capture`, recording with no network activity (the MediaNav dashboard runs in this phase), and `link`, Wi-Fi
scan then connection to a network; a phase with no second counted is absent. Each gives `seconds` counted; for cores 0
and 1, `load_permille` (mean) and `peak_permille` (busiest second), in thousandths, and `over_500`, `over_800`, the
seconds above those loads; the CAN frames received, `frames_per_s` (mean) and `peak_frames_per_s`. The load is the time not spent in the core's idle task;
interrupts taken while it ran count as idle, so the figure is a floor. Every status of a boot repeats the figures.

## 14. Dating a trip

The board has no set clock. `trip_start` picks the most reliable source:

```mermaid
flowchart TB
    S["Trip received"] --> A{"Valid time_anchor:<br/>after 2020,<br/>less than 1 h in the future?"}
    A -->|yes| R1["Exact time<br/>source anchor"]
    A -->|no| B{"Same boot_id<br/>as at reception?"}
    B -->|yes| R2["now - elapsed uptime<br/>source same_boot"]
    B -->|no| C{"Minute counter 350<br/>present and plausible date:<br/>less than 2 years, not future?"}
    C -->|yes| D{"Previous archive capture<br/>from another boot, counter<br/>agrees within 90 s?"}
    D -->|yes| R5["end of the previous one + 4 s<br/>source chained"]
    D -->|no| R3["offset + minutes × 60<br/>source vehicle_clock"]
    C -->|no| R4["reception - duration<br/>source reception, marked approximate"]
    R1 --> CAL["Recalibrates the counter offset<br/>status/clock.json"]
    R2 --> CAL
```

Whole-bus archive: each capture is dated on its first received chunk, with the NAS time at the start of the request.
The published trip then redates each capture on its `time_anchor` that arrived later (within 90 s), and a `chained`
capture without an anchor follows the previous one's offset (`sync.md`, "Dating").

## 15. Laptop ↔ NAS sync

`dcipher sync`, at the end of a recording and every 15 min through the systemd timer.

```mermaid
sequenceDiagram
    participant L as Laptop
    participant N as ingest

    L->>L: exclusive lock, otherwise "already running"
    L->>L: inventory: finished sessions only
    L->>N: GET /api/sessions
    N-->>L: name, size, date
    L->>L: plan: to send, to receive, conflicts
    loop Files to send, the database last
        L->>L: SHA-256
        L->>N: PUT /api/session-file/name?sha256=…&mtime_ns=…
        N->>N: writes, checks the hash
        N-->>L: outcome
    end
    loop Files to receive
        L->>N: GET /api/session-file/name
        N-->>L: file, X-Content-SHA256, X-Mtime-Ns
        L->>L: checks, keeps the date, renames
    end
    loop Trips completed by the NAS
        L->>N: HEAD /api/session-file/name?prefix_size=…&prefix_sha256=… (.bin)
        N-->>L: 200 extends, 409 does not
        L->>N: GET .bin, .log, .sqlite if the .bin extends
        L->>L: checks, renames all three together
    end
```

The database is transferred last, because it is what makes the trip appear in the dashboard.

```mermaid
flowchart TB
    F["File known on one side at least"] --> NAME{"Name in the closed list?<br/>.log .sqlite .redecode.sqlite<br/>.bin .dids.json"}
    NAME -->|no| IGN["Ignored: never -wal, -shm"]
    NAME -->|yes| BUSY{"Session in progress:<br/>no end, written less than 10 min ago?"}
    BUSY -->|yes| WAIT["Waits for the next run"]
    BUSY -->|no| WHERE{"Present where?"}
    WHERE -->|"laptop only"| PUSH["Sent"]
    WHERE -->|"NAS only"| PULL["Received"]
    WHERE -->|"both sides"| SIZE{"Same size?"}
    SIZE -->|yes| SAME["Nothing to do"]
    SIZE -->|no| RED{".redecode.sqlite?"}
    RED -->|yes| NEW["The newest wins"]
    RED -->|no| GROW{"Board trip (.bin) longer<br/>on the NAS, nothing longer here?"}
    GROW -->|no| CONF["Conflict reported, nothing is touched"]
    GROW -->|yes| PREF{"The NAS confirms:<br/>.bin and .log extend<br/>the laptop's?"}
    PREF -->|yes| TAKE[".bin, .log, .sqlite from the NAS<br/>taken together"]
    PREF -->|no| CONF
```

No deletion is propagated. Exit code 3: NAS unreachable, normal when off the network.

## 16. Dashboard API

`dash` service, port 30130 (NAS) or 8765 (laptop).

| Method, route | Response |
|---|---|
| `GET /` and UI files | page, scripts, styles |
| `GET /api/sessions` | trips, catalogue of signals and measurements |
| `GET /api/session/id/data` | measurements reduced to 20,000 points per signal |
| `GET /api/session/id/stats?from=&to=` | indicators, phases (`[offset_s, length_s, phase]`), histograms and speed per 5 km/h, measurement ranges with their shape and extreme instants, engine map, g-g cells and 95 % radius |
| `GET /api/session/id/events` | events, achieved rates |
| `GET /api/session/id/counts` | misses, refusals, error frames (live link) |
| `GET /api/session/id/live?after=` | SSE stream |
| `GET /api/overall` | every finished trip added up: totals, bands, speed per 5 km/h, engine map, ranges with percentiles and shape, extremes and their trip, one line per trip |
| `GET /api/board` | board status, NAS only |
| `POST`, `DELETE` (any route) | 405: read-only server |

Revalidating a file or a finished trip:

```mermaid
sequenceDiagram
    participant B as Browser
    participant S as dash
    B->>S: GET /api/session/id/data, Accept-Encoding gzip
    S-->>B: 200, ETag "abc-gz", Content-Encoding gzip
    Note over B: Cache-Control no-cache: kept, always revalidated
    B->>S: same request, If-None-Match "abc-gz"
    S-->>B: 304 without body
```

Live (Server-Sent Events):

```mermaid
sequenceDiagram
    participant B as Browser
    participant S as dash
    participant D as SQLite database in WAL
    participant R as dcipher record

    B->>S: GET /api/session/id/data
    S-->>B: measurements, last_rowid
    B->>S: GET /api/session/id/live?after=last_rowid
    loop Every 0.5 s
        R->>D: new rows, commit every second
        S->>D: rowid above the last one, 5,000 at most
        alt New rows
            S-->>B: data: rowid, samples
        else Nothing for 5 s
            S-->>B: keep-alive comment
        end
    end
    R->>D: ended_utc
    S-->>B: event ended
    B->>B: closes the stream, rereads the trip list
```
