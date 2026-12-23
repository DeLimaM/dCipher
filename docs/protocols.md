# Protocols

What travels between the car, the board, the NAS and the screens. Bytes are in hexadecimal.

```mermaid
flowchart LR
    ECU["«device»<br/>engine computer"]
    BOARD["«device»<br/>WiCAN"]
    LAPTOP["«device»<br/>laptop"]
    UNIT["«device»<br/>MediaNav"]
    NAS["«device»<br/>NAS"]
    WEB["«device»<br/>browser"]
    ECU ---|"CAN, ISO-TP,<br/>OBD-II, UDS"| BOARD
    BOARD ---|"slcan, X commands"| LAPTOP
    BOARD -->|"values.txt"| UNIT
    BOARD -->|"HTTP reception"| NAS
    NAS -->|"dashboard API"| WEB
```

| On the bus | Page |
|---|---|
| Frames, identifiers | [`can.md`](protocols/can.md) |
| Long messages | [`iso-tp.md`](protocols/iso-tp.md) |
| Current values, identification | [`obd.md`](protocols/obd.md) |
| Identifiers of the manufacturer | [`uds.md`](protocols/uds.md) |
| Frames sent without asking | [`broadcast-frames.md`](protocols/broadcast-frames.md) |

| Between machines | Page |
|---|---|
| Laptop and bridge | [`slcan.md`](protocols/slcan.md), [`usb-service.md`](protocols/usb-service.md) |
| Board to NAS: routes, codes | [`reception-api.md`](protocols/reception-api.md) |
| Board to NAS: one connection | [`board-session.md`](protocols/board-session.md) |
| Board to MediaNav key: packets | [`key-packets.md`](protocols/key-packets.md) |
| MediaNav key to dashboard | [`medianav/docs/values-file.md`](../medianav/docs/values-file.md) |
| NAS to browser | [`dashboard-api.md`](protocols/dashboard-api.md) |

| Files | Page |
|---|---|
| Trip: `.bin`, `.log` | [`trip-format.md`](protocols/trip-format.md) |
| Archive of the board | [`archive-format.md`](protocols/archive-format.md) |

| Exact formats kept by the NAS | Page |
|---|---|
| Status of the board | [`nas/device-status.md`](nas/device-status.md) |
| Polling list, decoding table | [`nas/board-tables.md`](nas/board-tables.md) |
| Settings, firmware manifest | [`nas/board-settings.md`](nas/board-settings.md), [`nas/firmware-update.md`](nas/firmware-update.md) |
