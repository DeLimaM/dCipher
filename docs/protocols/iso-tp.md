# ISO-TP

Splits a message longer than 7 bytes. The first half-byte of each frame gives its type.

| Type | Bytes |
|---|---|
| Single frame | `0L`, then L bytes (1 to 7) |
| First frame | `1L LL` (length on 12 bits), then 6 bytes |
| Consecutive frame | `2N` (number 1, 2... F, 0), then 7 bytes |
| Flow control | `30`, block size, separation time |

The VIN, 20 bytes:

```mermaid
sequenceDiagram
    participant T as Tester 7E0
    participant E as Engine 7E8
    T->>E: 02 09 02, single frame
    E->>T: 10 14 49 02 01 V V V, first frame
    T->>E: 30 00 00, flow control: send everything
    E->>T: 21 V V V V V V V
    E->>T: 22 V V V V V V V
```

Every request fits in a single frame, padded with `55`. The kernel (`can-isotp`) sends the flow control, the only other
frame the [guard](../../firmware/can-bus.md#read-only-guard) lets through. The board sends none: it only reads answers
of one frame.

## Listening

Values are decoded by listening, so an old capture can be decoded again. `PassiveIsoTp` puts the messages back together:

```mermaid
stateDiagram-v2
    state "Idle" as Idle
    state "Message in progress" as Busy
    [*] --> Idle
    Idle --> Busy: first frame
    Busy --> Idle: length reached
```

| Frame | Effect |
|---|---|
| Single frame | A whole message at once |
| First frame during a message | Starts the new one |
| Consecutive frame with the wrong number | Message dropped, error counted |
