# Settings of the board

What may change without flashing, apart from the polling list.

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    actor Board
    participant C as web/reception.py
    participant F as :BoardConfigFile
    participant W as infrastructure/board/settings.py

    Board->>C: GET /api/config?format=text, If-None-Match
    C->>F: current()
    opt file changed
        F->>W: parse_board_env(text)
        W-->>F: dict
        F->>W: write_board_config(values, secret)
        W-->>F: BoardConfig
    end
    F-->>C: BoardConfig, or the reason of the refusal
    C-->>Board: 200, 304, 404 without a file, 503 if refused
    Note over Board: keeps it in NVS, restarts to apply it once no capture runs
```

Source: the file of `--board-config` (on the NAS, `config/board.env`), in the format of `firmware/tools/provision.py`.

| Key | On the board |
|---|---|
| `WIFI_SSID`, `WIFI_PASS`, then `_1` to `_3` | Networks added after the provisioned ones, four in all; a provisioned name is never replaced |
| `HOTSPOT_SSID`, `HOTSPOT_PASS`, `TS_AUTHKEY`, `TS_URL` (all or none) | Replace the provisioned hotspot and Tailscale settings |
| `POLL` | `0` turns polling off; `1` keeps it only if the provisioning allowed it |
| `STOPSTART` | `0` leaves Stop & Start as the car sets it; `1` or nothing: the board [turns it off](../../firmware/stop-start.md), if it polls |
| `MEDIANAV_MAC`, `MEDIANAV_SECRET` (both or none) | Served, ignored by the firmware: it serves the key itself |
| `INGEST_URL`, `INGEST_TOKEN`, `BENCH`, `SYNC_URL`, `SYNC_TOKEN` | Ignored: provisioning only, so a mistake here cannot cut the board off |

Refused (503, names the key, never its value):

- unknown key, key given twice, SSID or password alone;
- SSID over 32 bytes, password outside 8 to 64 bytes, `TS_URL` other than `http://`, malformed MAC or secret;
- text over 2,048 bytes.

No setting reaches the whitelist, the bit rate or the polling bounds: they are compiled into the firmware.

## Text form

Read by `tcfg_parse` (`tripconf.h`); strings in hexadecimal, `end` gives the number of `wifi` lines.

```
dcipher-config 1
etag 4857ea1a65bf018b
wifi 486f6d65 70617373776f726431
hotspot 6950686f6e65206465204d 686f7473706f742d70617373
tailnet 687474703a2f2f3130302e39392e38392e35363a3330313331 74736b65792d617574682d616263
poll 1
end 1
```

It holds secrets: served behind the token only, without a JSON form, never logged. `etag`: hash of the content keyed
with the board's token, as it shows on the dashboard.

The response travels inside the WireGuard tunnel (Tailscale), over a known Wi-Fi as over the hotspot: a board without
Tailscale settings never connects.
