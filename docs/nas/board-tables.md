# Tables for the board

Two tables drawn from `definitions.yaml`: what to ask the car, how to decode the values of the MediaNav. The board
fetches the first at every connection; the second is built into its firmware, and changes with it.

```mermaid
%%{init: {"sequence": {"actorMargin": 15, "width": 100}}}%%
sequenceDiagram
    actor Board
    participant C as web/reception.py
    participant T as :BoardTable

    Board->>C: GET /api/poll?format=text, If-None-Match
    alt table ready
        C->>T: to_text()
        T-->>C: text
        C-->>Board: 200, or 304 if the board holds this etag
    else the board could not hold it
        C-->>Board: 503
    end
    Note over Board: checks each line again, keeps it in NVS
```

| Route | Table | Read by |
|---|---|---|
| `/api/poll` | `PollPlan` | `tc_poll_plan_parse` (`tripcore.h`) |
| `/api/decode` | `LiveTable` | `live_table_parse` (`livecore.h`), in the MediaNav key, from `live_table.h`: no board asks for this route |

Code: [`domain/boardtables`](classes/domain-boardtables.md). An `etag` depends on the content served only: a comment
changed in `definitions.yaml` does not make the board reload.

## Polling list

```
dcipher-poll 1
etag d6a0c2ccf70a2934
version 2026-11-11.1
ecu 7E0 7E8 55              request id, answer id, padding
timing 50 2000              interval between requests, wait for an answer (ms)
engine 186 0 2 2400         engine running: 2 bytes from byte 0 of frame 186 ≥ 2400
req 01 33 10000             service, identifier, period (ms)
req 22 2401 56
end 2                       number of requests
```

Identifiers in hexadecimal, the rest in decimal; the comments are not part of the text. The JSON form holds the same.

| Rule | Value |
|---|---|
| Asked | boost (about 17 per second), its setpoint, barometric pressure, soot mass |
| Never asked | what the bus gives; a signal marked `poll: false` only decodes older trips |
| 5 requests in a row without an answer | request paused if it had answered, dropped for the trip otherwise |
| Refused by the NAS (503) | over 48 requests, interval under 50 ms, period over 65,535 ms, service other than `01` and `22`, answer outside `7E8`-`7EF` or longer than one CAN frame, no engine condition, version over 23 characters, text over 4,096 bytes |
| Longest answer | 7 bytes with the echo: 5 for a PID, 4 for a DID; the board sends no flow control |

Each request goes through the whitelist on the NAS, then through the one fixed in the firmware.

## Decoding table

```
dcipher-decode 1
etag 4aad2c9d8bf17b12
version 2026-11-22.3
signals 6
sig map_kpa 01 0B 1 A 10 *
sig baro_kpa 01 33 1 A
sig boost_mbar 22 2401 2 A 256 * B +
bc coolant_can 5DA 1 0.0 A 40 -
der boost_kpa 2 0 1 #0 #1 -
der boost_rel_bar 2 1 2 #2 1000 / #1 100 / -
out coolant_can 0 - 1 3 1.0 0.0 0 1 215
out boost_rel_bar 2 - 2 5 1.0 0.0 0 0 4 0.01 0.0 0 0
end 2
```

| Line | Content |
|---|---|
| `sig`, `bc`, `der` | Polled, broadcast, derived signal; formula in postfix form |
| `rate` | `<name> <counter> <modulo> <max step> <window> <min span> <emit every> <gap> <restart>` |
| `per` | `<name> <rate> <speed> <factor> <scale> <min speed>` |
| `out` | `<key> <digits> <cap or -> <sources>`, then per source `<signal> <factor> <offset> <count> <valid>… <count> <skip>…` |

- Keys are those of the [contract](../../contract/README.md) (`KEYS`); `dashboard_table` chooses the measure of each.
- The first source that has a finite value gives it: here boost comes from `boost_rel_bar`, otherwise from
  `boost_kpa` × 0.01. Coolant drops the raw 215 (`0xFF` in the frame). No source left: the MediaNav shows `--`.
- `rate` and `per` (`Flow`): steps of the fuel counter over 2 s, at most once a second, 0 once it stays still; then per
  distance, no value under 5 km/h. The NAS dates a point at the middle of the window, the board at its end.
- Numbers are written as Python does, sums done as CPython 3.12 does: both sides agree to the bit (`LiveReference`).
- Limits (503 beyond, `livecore.h`): 160 signals, 2,048 formula tokens, 384 constants, 24 values with keys of 19
  characters, 4 sources, 8 filtered values per list; a source missing from
  `definitions.yaml` is refused too.
- `firmware/tools/gen_tables.py` writes the same table in `live_table.h`, the one the key uses.
