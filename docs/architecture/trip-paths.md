# The two paths of a trip

```mermaid
flowchart TB
    BUS(("CAN bus"))
    subgraph B["Board alone: every drive"]
        B1["Recorder"] --> B2[("microSD")] --> B3["Upload"]
    end
    subgraph A["Laptop in the car: development"]
        A1["slcan bridge"] --> A2["dcipher record"] --> A3[("sessions<br/>on the laptop")]
    end
    BUS --> B1
    BUS --> A1
    B3 -->|"PUT /api/archive"| N1["ingest: cut into trips,<br/>date, decode"]
    N1 --> N2[("sessions<br/>on the NAS")] --> N3["dash"]
    A3 --> A4["dcipher dash"]
```

Same decoding code, same files at the end. Only the board's path reaches the NAS.

| | Board alone | Laptop |
|---|---|---|
| Frames kept | All, about 45 MB/h | All, about 205 MB/h |
| Polls the engine computer | Not by default ([polling](../../firmware/polling.md)) | Yes, unless `--listen-only` |
| Cut and decoded | On the NAS, as data arrives ([reception](../reception.md)) | While recording ([recording](../recording.md)) |
| Memory freed | Once the NAS returned the hash | - |
