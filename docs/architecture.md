# Architecture

How the stack fits together: machines, network, modules, processes, storage. The detail of the exchanges (frames, bytes, requests) is in [`protocols.md`](protocols.md).

Diagrams are in Mermaid, rendered directly by GitHub.

**Contents**: [1. Machines](#1-machines-and-links) · [2. Trip paths](#2-the-two-paths-of-a-trip) · [3. NAS](#3-deployment-on-the-nas) · [4. Network](#4-network-and-access) · [5. Modules](#5-python-modules) · [6. Command](#6-the-dcipher-command) · [7. Recording](#7-recording-on-the-laptop) · [8. Decoding](#8-from-the-bus-to-measurements) · [9. Storage](#9-storage) · [10. Dashboard server](#10-dashboard-server) · [11. UI](#11-web-ui) · [12. Firmware](#12-firmware) · [13. Read-only](#13-read-only-the-barriers)

## 1. Machines and links

```mermaid
flowchart TB
    subgraph CAR["Car: Sandero 1.5 dCi"]
        direction LR
        ECU["Bosch engine ECU<br/>requests 7E0, responses 7E8"] --- BUS(("CAN bus<br/>500 kbit/s"))
        OTHERS["Other ECUs<br/>broadcast frames"] --- BUS
        BUS --- OBD["OBD port<br/>6 CAN-H, 14 CAN-L<br/>16 +12 V, 4 ground"]
    end

    subgraph ADAPTER["Adapter"]
        direction LR
        WICAN["WiCAN Pro, dCipher firmware<br/>slcan bridge or standalone recorder<br/>whole-bus archive on microSD"]
    end

    subgraph LAPTOP["Laptop t14sg4"]
        CAN0["can0: slcand + SocketCAN"]
        REC["dcipher record"]
        LOCAL[("local sessions")]
        DASHL["dcipher dash<br/>127.0.0.1:8765"]
        USBC["dcipher board"]
        CAN0 --> REC --> LOCAL --> DASHL
    end

    subgraph NAS["TrueNAS NAS"]
        INGEST["dcipher ingest<br/>:30131"]
        DATA[("data/sessions")]
        DASHN["dcipher dash<br/>:30130"]
        INGEST --> DATA --> DASHN
    end

    HETZNER[("Hetzner Storage Box<br/>encrypted backup")]
    BROWSER["Browser"]

    OBD <--> WICAN
    WICAN <-->|"USB: slcan"| CAN0
    WICAN -->|"USB: X commands, status"| USBC
    WICAN -->|"Wi-Fi or iPhone hotspot: PUT /api/archive"| INGEST
    DATA -->|"nightly"| HETZNER
    DASHN --> BROWSER
    DASHL --> BROWSER
```

## 2. The two paths of a trip

A trip is recorded by two paths. Both go through the same decoding code (`domain/signals/`, `infrastructure/sessions/frame_recorder.py`) and produce the same
files. Only the board's reaches the NAS: the laptop is a development tool, its sessions stay on it.

```mermaid
flowchart TB
    BUS(("CAN bus"))

    subgraph A["A. Laptop in the car"]
        A1["USB slcan bridge"] --> A2["dcipher record<br/>polls and listens"]
        A2 --> A3[".log + .sqlite<br/>whole bus"]
        A3 --> A4["dcipher dash<br/>on the laptop"]
    end

    subgraph B["B. Board alone"]
        B1["Standalone recorder<br/>whole bus, unfiltered"] --> B2["Archive<br/>microSD or internal memory"]
        B2 --> B3["PUT /api/archive<br/>oldest first, known Wi-Fi or hotspot,<br/>through Tailscale"]
    end

    BUS --> A1
    BUS --> B1

    STORE[("NAS: data/sessions<br/>.bin, .log, .sqlite")]
    B3 -->|"ingest: archive, splitting, decoding"| STORE
    STORE --> VIEW["Dashboard"]
```

| | A. Laptop | B. Board alone |
|---|---|---|
| Frames kept | all (~205 MB/h) | all (~45 MB/h, binary format) |
| Polls the ECU | yes | not by default (`POLL=1` for yes), list supplied by the NAS |
| Splitting, decoding | on the laptop, while recording | on the NAS, as data arrives |
| Freeing the card | not applicable | sectors marked as sent when the NAS returns the hash |

## 3. Deployment on the NAS

```mermaid
flowchart TB
    subgraph NAS["«device» TrueNAS, app dcipher"]
        subgraph INGEST["«container» ingest, user 568, read-only root"]
            I1["«artifact» dcipher ingest<br/>0.0.0.0:30131, the board's token"]
        end
        subgraph DASH["«container» dash, user 568, read-only root"]
            D1["«artifact» dcipher dash<br/>0.0.0.0:30130, read-only"]
        end
        subgraph DATASET["«dataset» apps/dCipher, SSD"]
            TOKEN[("config/")]
            OTHER[("data/archive/, data/bus/")]
            SESSIONS[("data/sessions/, data/status/")]
            SRC[("src/")]
        end
    end
    HETZNER[("«device» Hetzner<br/>encrypted, nightly, data/ only")]

    I1 -->|"reads"| TOKEN
    I1 -->|"writes"| OTHER
    I1 -->|"writes"| SESSIONS
    D1 -->|"reads"| SESSIONS
    I1 -->|"runs"| SRC
    D1 -->|"runs"| SRC
    OTHER --> HETZNER
    SESSIONS --> HETZNER
```

The image only provides Python: updating the code does not rebuild it. Procedure:
[`deploy/nas/README.md`](../deploy/nas/README.md).

## 4. Network and access

```mermaid
flowchart LR
    BOARD["«device» ESP32 board"]
    USER["«device» Browser"]
    subgraph NAS["«device» NAS"]
        INGEST["«container» ingest :30131"]
        DASH["«container» dash :30130"]
    end

    BOARD -->|"Tailscale, token"| INGEST
    USER -->|"LAN, Tailscale (ACL) or reverse proxy"| DASH
```

The board always goes through its tunnel, from a known Wi-Fi or the hotspot. The dashboard has no authentication:
addresses, names and Tailscale ACLs restrict it. Checks in order, and refusals:
[`nas/http-request.md`](nas/http-request.md).

## 5. Python modules

The code of the NAS is in layers; the tools of the laptop, `logger` and `board`, stay apart.

| Question | Page |
|---|---|
| Which packages, which classes? | [`nas/packages.md`](nas/packages.md), one page per package |
| How does a trip arrive? | [`reception.md`](reception.md), [`nas/dating.md`](nas/dating.md) |
| How does a trip open? | [`nas/open-a-trip.md`](nas/open-a-trip.md) |
| How is a frame decoded? | [`nas/decoding.md`](nas/decoding.md) |
| How is a request checked? | [`nas/http-request.md`](nas/http-request.md) |
| What does the NAS give the board? | [tables](nas/board-tables.md), [settings](nas/board-settings.md), [firmware](nas/firmware-update.md) |
| What does the board say? | [`board-status.md`](board-status.md), [fields](nas/device-status.md) |

| External library | Reserved for |
|---|---|
| `python-can`, `AF_CAN` socket | `logger` |
| `pyserial` | `board` |

## 6. The `dcipher` command

Each module declares its subcommands. Without `python-can`, as on the NAS image once rebuilt, the bus commands disappear and the rest works.

```mermaid
flowchart LR
    ROOT["dcipher<br/>cli.py"]
    ROOT --> VC["composition/viewing_commands"]
    VC --> DASH["dash"]
    VC --> RED["redecode"]
    ROOT --> LC["logger/commands"]
    ROOT --> SC["composition/reception_commands"]
    ROOT --> YC["board/commands"]
    LC --> R["record"]
    LC --> ID["identify"]
    LC --> SIM["sim"]
    LC --> DI["dids"]
    LC --> DC["dids-compare"]
    SC --> IN["ingest"]
    YC --> BO["board status, sd, sd-check"]
```

## 7. Recording on the laptop

`bench/record.sh` (the `dcipher` alias without arguments) chains bringing up the bridge, recording and closing the
bridge. The session opens afterwards with `dcipher dash`.

```mermaid
sequenceDiagram
    actor U as Driver
    participant S as record.sh
    participant P as bridge.sh
    participant R as dcipher record

    U->>S: dcipher
    S->>S: looks for the board (Espressif VID 303a)
    S->>U: engine running, Enter to start
    S->>P: sudo bridge.sh up --normal
    P->>P: slcan, can-isotp, slcand, can0 up
    S->>R: record --iface can0 --transmit-on-real-bus --no-uds
    U->>S: Ctrl-C once parked
    R-->>S: end, summary
    S->>P: sudo bridge.sh down
```

Within `record`, three threads share the work:

```mermaid
flowchart TB
    subgraph THREADS["dcipher record process"]
        direction TB
        POLLER["Main thread: Poller<br/>one request every 50 ms at most"]
        NOTIFIER["python-can Notifier thread<br/>receives every frame"]
        COMMIT["Commit thread<br/>every second"]
    end

    LIST["domain/signals/whitelist.py<br/>check_request"]
    ISO["Kernel ISO-TP socket"]
    RAWS["Raw CAN socket"]
    BUS(("can0"))
    LOG[(".log")]
    DB[(".sqlite in WAL")]

    POLLER --> LIST --> ISO --> BUS
    BUS --> RAWS --> NOTIFIER
    NOTIFIER -->|"every frame"| LOG
    NOTIFIER -->|"samples"| DB
    COMMIT -->|"flush"| LOG
    COMMIT -->|"commit"| DB
```

The poller decodes nothing. Responses are decoded by the listener: the same path serves recording, listen-only and recomputation.

## 8. From the bus to measurements

Sequence, frames read and choice of a source: [`nas/decoding.md`](nas/decoding.md).

## 9. Storage

```mermaid
erDiagram
    SESSION {
        int id PK "always 1"
        text started_utc
        text ended_utc "empty while the trip runs"
        text iface
        text mode
        text vin
        text defs_version
        text defs_sha256
        text raw_file
        text tool_version
    }
    SIGNAL {
        text name PK
        text label
        text unit
        text source
    }
    SAMPLE {
        real ts
        text signal "signal name"
        real value
    }
    EVENT {
        real ts
        text kind
        text detail
    }
    SIGNAL ||--o{ SAMPLE : "measured by"
```

One database per session, written in WAL mode. The `sample_signal_ts (signal, ts)` index serves per-signal reads.

```
~/.local/share/voiture-ecu/sessions/     laptop
/mnt/apps/dCipher/data/sessions/         NAS
├── 20261108T132228Z.log                 raw, candump format, replayable with canplayer
├── 20261108T132228Z.sqlite              decoded layer at recording time
├── 20261108T132228Z.redecode.sqlite     recomputed with newer definitions, preferred for display
├── 20261108T132228Z.bin                 trip received from the board, as is
├── 20261107T160217Z.dids.json           identifier inventory
└── .cache/                              trip descriptions, ready answers, All trips summaries, rebuilt if deleted (infrastructure/tripcache/)

/mnt/apps/dCipher/
├── src/                 the code that runs
├── config/ingest-token  the board's token, 32 characters at least
├── config/board.env     board settings served at /api/config (optional)
└── data/                only what cannot be replaced: backed up
    ├── sessions/
    ├── archive/         whole bus sent by the board
    ├── bus/             splitting of the archive into trips
    └── status/          device.json, boots.jsonl, heap.jsonl, wakes.jsonl, clock.json
```

## 10. Dashboard server

One request: [`nas/http-request.md`](nas/http-request.md). Opening a trip, answers prepared ahead:
[`nas/open-a-trip.md`](nas/open-a-trip.md). Classes: [`web/dashboard`](nas/classes/web-dashboard.md).

## 11. Web UI

Classic scripts, no library and no build step, loaded in this order and sharing a single state `S`:

```mermaid
flowchart LR
    T["theme.js<br/>theme, before the stylesheet"] --> B["base.js<br/>state, formats, measurements, icons, tooltips"]
    B --> P["plot.js, cluster.js, gauges.js<br/>canvas drawing: tracks;<br/>dials, gauges, overview, engine map"]
    P --> C["dash.js, stats.js,<br/>diagnostics.js<br/>page building"]
    C --> V["trips.js, view.js, pointer.js<br/>trips, page registry, rendering,<br/>link; pointer, selection"]
    V --> A["app.js<br/>startup"]
    A --> X["board.js"]
```

A page is built once (`render`), then each frame only writes values:

```mermaid
flowchart TB
    TICK["tick, every frame"] --> ADV{"Playback?"}
    ADV -->|"playback"| T1["Advance S.t according to speed"]
    ADV -->|"paused, nothing new"| WAIT["Nothing to do"]
    T1 --> FRAME["paintFrame"]

    FRAME --> NODES["paintNodes: values,<br/>bars, min/max, alerts"]
    NODES --> DRAW["Each canvas: off-screen background<br/>if its key changed, then cursor"]
    DRAW --> BAR{"200 ms<br/>elapsed?"}
    BAR -->|yes| PT["Bottom bar, shareable link"]
```

Every 3 s, the trip list is reread if the page is visible; the open trip is not reread (an incomplete one shows its mark, and is read again when opened again). After a trip is opened, the previous and next complete ones are preloaded when idle.

## 12. Firmware

### Choosing the mode at boot

```mermaid
flowchart TB
    BOOT["app_main"] --> MARK{"Bridge mark<br/>in RTC memory?"}
    MARK -->|"yes: the laptop asked<br/>(vendor request on the key)"| BRIDGE["slcan bridge<br/>USB-Serial-JTAG"]
    MARK -->|"no: every other boot"| AUTO["Standalone recorder<br/>and MediaNav key on the OTG USB"]
    BRIDGE -->|"computer gone 3 s: restart"| BOOT
    AUTO -->|"request acknowledged:<br/>capture closed, mark, restart"| BOOT
```

### Bridge mode

```mermaid
flowchart TB
    TWAI["TWAI controller<br/>GPIO15 TX, GPIO16 RX"] -->|"interrupt"| Q["Receive queue<br/>256 frames"]
    Q --> BT["bus_task<br/>core 1, priority 6"]
    BT -->|"slcan text, in blocks"| USB["USB-Serial-JTAG"]
    USB -->|"direct FIFO read"| HT["host_task<br/>core 0, priority 5"]
    HT --> PARSE["slcan_handle_line"]
    PARSE --> GUARD{"slcan_tx_allowed"}
    GUARD -->|"accepted"| POOL["Transmit pool<br/>8 frames, 16 attempts at most"]
    GUARD -->|"refused"| BELL["BELL, nothing on the bus"]
    POOL --> TWAI
    PARSE -->|"X lines, channel closed"| SVC["usb_service: status, microSD, sleep"]
```

### Standalone mode

```mermaid
flowchart TB
    subgraph LOGGER["logger_task: core 1, priority 8"]
        Q["TWAI queue"] --> CAP["tc_capture_frame<br/>capture start, end"]
        CAP --> ENC["Encoding, every frame"]
        POLL["tc_poll_next<br/>if POLL=1, engine running, 50 ms at least"]
        HK["housekeeping<br/>overflows, time anchor, end of capture"]
    end

    subgraph WRITER["archive: core 1, priority 7"]
        BUF["4 KB buffers<br/>pool of 256 in PSRAM"] --> STOREC{"microSD?"}
        STOREC -->|yes| SD[("microSD<br/>sector ring")]
        STOREC -->|"no, or 3 failures"| FLASH[("trips partition<br/>12.5 MB")]
    end

    subgraph NET["net_task: core 0, priority 4"]
        SCAN["Scan<br/>every 30 s, never during a capture"] --> PICK["Strongest network of the list,<br/>hotspot included;<br/>Tailscale on all"]
        PICK --> SESSION["Time, polling list,<br/>archive oldest first, status"]
    end

    LED["led_task<br/>priority 2"]
    NAS["NAS: ingest"]
    TWAIT["TWAI"]
    NVS[("NVS: polling list")]

    TWAIT --> Q
    POLL -->|"slcan_tx_allowed"| TWAIT
    ENC --> BUF
    SD --> SESSION
    FLASH --> SESSION
    SESSION <-->|"HTTP"| NAS
    SESSION --> NVS
    NVS --> POLL
    SESSION --> LED
```

### Life of an archive sector

A *capture* runs from the first frame until 10 s of silent bus; trips are split by the NAS.

```mermaid
stateDiagram-v2
    [*] --> InRAM: capture frames
    InRAM --> Written: buffer full, capture closed, sleep
    InRAM --> Lost: no free buffer, counted (archive_lost)

    state Written {
        [*] --> Waiting
        Waiting --> Uploading: link to the NAS
        Uploading --> Waiting: failure, new attempt
    }

    Written --> Sent: hash confirmed by the NAS
    Written --> Overwritten: ring full, oldest unsent, counted
    Sent --> [*]: sector reused
    Overwritten --> [*]
```

Recorder LED colour (WiCAN Pro) according to where the data stands; the rhythm follows the board (solid = capture,
flash every 2 s = awake, 5 Hz = uploading). Details: `firmware/led.md`.

```mermaid
stateDiagram-v2
    [*] --> Green: nothing waiting
    Green --> Magenta: capture kept off-network
    Magenta --> Magenta5Hz: connected, sending the backlog
    Magenta5Hz --> Green: everything is on the NAS
    Magenta5Hz --> Magenta: link lost or upload failed
```

### Board status on the dashboard

`BoardStatus.state` (`domain/board/board_status.py`) decides from the last `POST /api/device`, by priority:

```mermaid
flowchart TB
    S["device.json"] --> NEVER{"Received at least once?"}
    NEVER -->|no| N["never: no contact"]
    NEVER -->|yes| UP{"state uploading<br/>for less than 2 min?"}
    UP -->|yes| U["uploading"]
    UP -->|no| AL{"Archive failure, write errors,<br/>overwritten sectors, losses, bus-off,<br/>lost frames?"}
    AL -->|yes| A["alert"]
    AL -->|no| PE{"Sectors waiting?"}
    PE -->|yes| W["waiting"]
    PE -->|no| O["ok: everything sent"]
```

## 13. Read-only: the barriers

The project rule is enforced by several independent layers, from the command down to the hardware.

```mermaid
flowchart TB
    REQ["Requested request"] --> B0{"logger module?<br/>tests/test_architecture.py"}
    B0 -->|no| X0["No path to the bus"]
    B0 -->|yes| B1{"Real interface?<br/>--transmit-on-real-bus required"}
    B1 -->|"refused"| X1["Stop before any transmission"]
    B1 -->|"vcan or option given"| B2{"domain/signals/whitelist.py<br/>services 01, 03, 09, 19, 22"}
    B2 -->|"refused"| X2["ForbiddenRequest, nothing is sent"]
    B2 -->|"accepted"| B3["IsoTpClient.request<br/>the only transmit path"]
    B3 --> B4{"slcan_tx_allowed<br/>same list in the firmware"}
    B4 -->|"refused"| X4["BELL, nothing on the bus"]
    B4 -->|"accepted"| B5{"Channel open for transmit?<br/>Listen-only: no TX pin"}
    B5 -->|"listen-only"| X5["Transmission physically impossible"]
    B5 -->|"yes"| BUS(("CAN bus"))
```

The stock WiCAN firmware filters nothing: with it, `whitelist.py` remains the only barrier on the transmit side.
