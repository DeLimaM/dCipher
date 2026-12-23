# OBD-II

| Service | Request | Answer | Gives |
|---|---|---|---|
| `01` | `01 PID` | `41 PID data` | Current values |
| `03` | `03` | `43 ...` | Stored faults |
| `09` | `09 InfoType` | `49 InfoType ...` | `02` VIN, `04` CALID, `0A` name |

```mermaid
sequenceDiagram
    participant P as Poller
    participant E as Engine computer
    Note over P,E: once
    P->>E: 09 02, 09 04, 09 0A
    E-->>P: VIN, CALID, name
    loop masks 00, 20, 40...
        P->>E: 01 00
        E-->>P: 41 00, supported PIDs
    end
    Note over P,E: then, 50 ms at least between two requests
    loop signal whose turn is closest
        P->>E: 01 33
        alt answer
            E-->>P: 41 33 data
        else nothing within 2 s
            Note over P: miss event
        end
    end
```

Timings: `poll` section of `definitions.yaml`.

## Reading an answer

PID `0C`, formula `(A*256+B)/4`:

| Step | Value |
|---|---|
| Frame `7E8` | `04 41 0C 1A F8 AA AA AA` |
| ISO-TP: 4 bytes | `41 0C 1A F8` |
| Data | A = `1A`, B = `F8` |
| Value | (26 × 256 + 248) / 4 = 1726 rpm |

**Supported PIDs**: 4 bytes, one bit per PID from `base + 1`, most significant first. The last bit announces the next
mask.
