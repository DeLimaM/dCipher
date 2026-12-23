# CAN

500 kbit/s, 11-bit identifiers, 8 bytes at most per frame, on pins 6 (CAN-H) and 14 (CAN-L) of the OBD port.

```mermaid
flowchart TB
    APP["<b>Signals</b><br/>definitions.yaml"] --> OBD["<b>OBD-II</b><br/>services 01, 03, 09"]
    APP --> UDS["<b>UDS</b><br/>services 19, 22"]
    OBD --> TP["<b>ISO-TP</b><br/>long messages"]
    UDS --> TP
    TP --> CAN["<b>CAN</b>"]
    APP -->|"broadcast frames"| CAN
```

| Identifier | Sent by | Role |
|---|---|---|
| `7DF` | Tester | Request to every computer |
| `7E0` to `7E7` | Tester | Request to one computer; `7E0`: engine |
| `7E8` to `7EF` | Computer | Answer; `7E8`: engine |
| `186`, `354`, `350`... | Computers | [Broadcast frames](broadcast-frames.md) |

The lower the identifier, the higher the priority: a request (`7E0`) is among the last served, hence the
[retries of the firmware](../../firmware/can-bus.md#transmitting).

## From the laptop to the bus

```mermaid
sequenceDiagram
    participant C as IsoTpClient
    participant K as Kernel
    participant D as slcand
    participant F as Firmware
    participant B as CAN bus
    C->>K: 01 0C
    K->>D: 7E0, 02 01 0C 55 55 55 55 55
    D->>F: t7E0802010C5555555555
    F->>F: slcan_tx_allowed
    F->>B: frame
```
