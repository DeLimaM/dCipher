# Read-only: the barriers

No request here can write to the car. Each barrier holds alone. One frame that is not a request leaves the board:
[the press of the Stop & Start button](#the-one-exception).

```mermaid
flowchart TB
    REQ["Request"] --> B1["<b>1. Only logger/ reaches the bus</b><br/>tests/test_architecture.py"]
    B1 --> B2["<b>2. Real bus: option required</b><br/>--transmit-on-real-bus"]
    B2 --> B3["<b>3. Whitelist</b><br/>whitelist.py, check_request"]
    B3 --> B4["<b>4. Same whitelist in the firmware</b><br/>slcan_tx_allowed"]
    B4 --> B5["<b>5. Listen-only by default</b><br/>no TX pin"]
    B5 --> BUS(("CAN bus"))
```

The board alone starts at barrier 4; its polling is off by default.

| Service | Allowed | Length |
|---|---|---|
| `01` current values | 1 to 6 PIDs | 2 to 7 bytes |
| `03` stored faults | No parameter | 1 byte |
| `09` identification | One InfoType | 2 bytes |
| `19` fault details | A sub-function | 2 to 7 bytes |
| `22` identifiers | Whole 2-byte identifiers | 3, 5 or 7 bytes |

Everything else is refused, whether it has a name or not: `04`, `10`, `11`, `14`, `27`, `2E`, `2F`, `31`, `34`, `3E`...
Allowed identifiers: `7DF`, `7E0` to `7E7`.

Adding a service is a decision made in `src/dcipher/domain/signals/whitelist.py` only; the firmware rules are generated
from it. The factory firmware of the WiCAN filters nothing: with it, barriers 4 and 5 do not exist.

## The one exception

The recorder presses the Stop & Start button once per ignition: [`firmware/stop-start.md`](../../firmware/stop-start.md).
It goes around barriers 1 to 4, with its own guard:

| Barrier | Where |
|---|---|
| Copy of the `4AC` just received, only the two bits of the button changed | `ss_press_allowed`, called by `board_can.c` |
| At most one every 10 s, whatever asks for it | `board_can_press_stopstart` |
| Out of reach of the bridge and of the logger | `slcan_tx_allowed` and `whitelist.py` still refuse `4AC` |
| Off without `POLL=1`, or with `STOPSTART=0` on the NAS | `auto_config.c` |
