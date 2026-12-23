# UDS

| Service | Request | Answer |
|---|---|---|
| `22` read by identifier | `22` identifier (2 bytes) | `62` identifier, data |
| `19` read faults | `19` sub-function | `59 ...` |
| Refusal | | `7F` service, code |

```mermaid
sequenceDiagram
    participant C as IsoTpClient
    participant E as Engine computer
    C->>E: 22 24 01, boost pressure
    alt answer
        E-->>C: 62 24 01 A B
    else busy
        E-->>C: 7F 22 78
        Note over C: waits up to 5 s more
        E-->>C: 62 24 01 A B
    else refusal
        E-->>C: 7F 22 31
    end
```

| Code | Meaning | Laptop | Board |
|---|---|---|---|
| `11` | Service not supported | Stops the sweep | Stops polling until the next engine start |
| `31` | Unknown identifier | Drops the signal at the third refusal | The same |
| `78` | Answer coming | Waits up to 5 s | Keeps waiting |

What may be asked: [`architecture/read-only.md`](../architecture/read-only.md).
