# Settings of the board

Two layers: what is needed to reach the NAS is written by hand, the rest comes from the NAS, without flashing.

```mermaid
flowchart LR
    ENV["«artifact»<br/>keys/board.env<br/>on the NAS"] -->|"provision.py, over USB"| BOOT[("NVS<br/>bootstrap")]
    CONF["«artifact»<br/>config/board.env<br/>on the NAS"] -->|"GET /api/config"| NAS[("NVS<br/>NAS settings")]
    BOOT --> USE["Settings in use<br/>read at boot"]
    NAS --> USE
```

| Setting | Bootstrap | NAS |
|---|---|---|
| Known networks | One at least | Added after them, four in all, never replaced |
| Hotspot, Tailscale | Optional | Replace the provisioned ones |
| Polling | `POLL`: a ceiling | Can turn it off, never on |
| [Stop & Start press](stop-start.md) | On with polling | `STOPSTART=0` turns it off |
| Token of the NAS | Yes | Never: a mistake cannot cut the board off |

Compiled in, never served: whitelist, bit rate, polling bounds, sleep thresholds.

## New settings from the NAS

```mermaid
stateDiagram-v2
    state "In use" as Used
    state "Kept, not in use" as Stored
    [*] --> Used
    Used --> Stored: NAS serves others, valid
    Stored --> Used: restart, once no capture runs
    Stored --> Stored: still not applied, reported in last_error
```

Never two restarts in a row for the same settings. The status gives both (`config.applied`, `config.stored`). Format:
[`docs/nas/board-settings.md`](../docs/nas/board-settings.md).

## Provisioning

WiCAN on the OBD port, ignition off, USB-C to the laptop, `python` of the ESP-IDF environment:

```sh
PATH=$HOME/.espressif/python_env/idf6.0_py3.12_env/bin:$PATH
python firmware/tools/provision.py            # checks the settings
python firmware/tools/provision.py --flash    # writes them
```

| | |
|---|---|
| Source | `keys/board.env` on the NAS, read over ssh, or `--env FILE`; nothing stays on the laptop |
| Kept | The archive |
| Erased | Lists and settings from the NAS (fetched again), Tailscale identity: the key must be reusable and pre-approved |
| Without provisioning | The board records, sends nothing, does not poll |
