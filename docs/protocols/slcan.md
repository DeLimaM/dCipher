# slcan

Text protocol between the laptop and the [bridge](../../firmware/bridge.md); each command ends with `\r`.

```mermaid
sequenceDiagram
    participant L as slcand
    participant F as Firmware
    participant B as CAN bus
    L->>F: S6
    alt listen-only, default
        L->>F: L
    else bridge.sh up --normal
        L->>F: O
    end
    B->>F: frames
    F-->>L: t1868..., t7E88...
    L->>F: t7E0802010C5555555555
    alt allowed
        F->>B: frame, 16 attempts at most
        F-->>L: z
    else refused
        F-->>L: BELL
    end
    L->>F: C
```

| Command | Effect | Answer |
|---|---|---|
| `S6` | 500 kbit/s, **the only speed** | `\r` |
| `O`, `L` | Opens: normal, listen-only | `\r` |
| `C` | Closes, at any time | `\r` |
| `tIIILDD...` | Sends an 11-bit frame | `z\r`, or BELL |
| `TIIIIIIIILDD...` | 29-bit frame: always refused | BELL |
| `V`, `N` | Version, serial number | `V0100\r`, `NVECU\r` |
| `F` | [Status flags](../../firmware/can-bus.md#status-flags-f-command) | `Fxx\r` |
| `Z0`, `Z1` | Timestamps off, on | `\r` |
| `X...` | [Service](usb-service.md), channel closed only | |

`t7E8804410C1AF8AAAAAA` reads: identifier `7E8`, length `8`, then 8 bytes.
