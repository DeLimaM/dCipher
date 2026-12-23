# Recording with the laptop

A development tool: nothing in service depends on it. `bench/record.sh` does everything, the WiCAN on the OBD port and
on USB.

```mermaid
sequenceDiagram
    actor U as Driver
    participant S as record.sh
    participant P as bridge.sh
    participant R as dcipher record

    U->>S: start
    S->>S: waits for the bridge (USB vendor 303a)
    S->>U: engine running? Enter
    S->>P: up --normal
    P->>P: can-isotp, slcand, can0
    S->>R: record --iface can0 --transmit-on-real-bus --no-uds
    U->>S: Ctrl-C once parked
    R-->>S: end
    S->>P: down
```

The board shows the MediaNav key first: `firmware/tools/usb_bridge.py` asks it for the
[bridge](../firmware/bridge.md).

## Inside `dcipher record`

```mermaid
flowchart LR
    POLL["«thread» Poller<br/>one request at a time"] --> WL["whitelist.py"] --> ISO["ISO-TP socket<br/>of the kernel"]
    ISO --> BUS(("can0"))
    BUS --> LIS["«thread» listener<br/>FrameRecorder"]
    LIS --> LOG[(".log")]
    LIS --> DB[(".sqlite")]
    COMMIT["«thread» commit<br/>every second"] --> DB
```

The poller decodes nothing: values come from **listening to the bus**. The same path serves recording, listen-only,
`redecode` and the board's trips ([decoding](nas/decoding.md)).

| File in `src/dcipher/logger/` | Role |
|---|---|
| `transport.py` | `IsoTpClient.request`, the only transmit path |
| `poller.py` | Identification, then the loop; counts misses |
| `recorder.py` | Plugs the listener into python-can |
| `dids.py` | Inventory of identifiers |
| `sim.py` | Simulated engine computer, on `vcan` only |

## Without transmitting

`--listen-only`: speed, engine speed, torque, load, coolant, consumption still come from the frames of the bus. Boost,
its target, barometric pressure and soot stay empty.

## Limits

- One PID per request, though answers with several are read.
- No recovery when the bridge disconnects.
