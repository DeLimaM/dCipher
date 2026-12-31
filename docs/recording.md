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
    S->>S: dcipher build
```

The board shows the MediaNav key first: `firmware/tools/usb_bridge.py` asks it for the
[bridge](../firmware/bridge.md).

## Inside `dcipher record`

```mermaid
flowchart LR
    POLL["«thread» Poller<br/>one request at a time"] --> WL["whitelist.py"] --> ISO["ISO-TP socket<br/>of the kernel"]
    ISO --> BUS(("can0"))
    BUS --> LIS["«thread» listener<br/>Recorder"]
    LIS --> LOG[(".log")]
    POLL -->|"misses, refusals"| LOG
    LOG -->|"dcipher build"| TRIP[(".trip")]
```

While driving, the frames are only written down: values come from **reading the log** once it is over, along the same
path as the trips of the board ([decoding](nas/decoding.md)). `record.sh` ends with `dcipher build`; a recording cut
short is read up to its last whole line.

| File in `src/dcipher/logger/` | Role |
|---|---|
| `transport.py` | `IsoTpClient.request`, the only transmit path |
| `poller.py` | Identification, then the loop; counts misses |
| `recorder.py` | Writes to the log what python-can receives |
| `dids.py` | Inventory of identifiers |
| `sim.py` | Simulated engine computer, on `vcan` only |

## Without transmitting

`--listen-only`: speed, engine speed, torque, load, coolant, consumption still come from the frames of the bus. Boost,
its target, barometric pressure and soot stay empty.

## Limits

- One PID per request, though answers with several are read.
- No recovery when the bridge disconnects.
