# Live values (`core/keylive.c`)

The raw bus becomes [`values.txt`](../../../contract/README.md#valuestxt), with the same results as the NAS.

```mermaid
flowchart LR
    P["Packets<br/>25 ms at most"] --> RX["buslink<br/>counts losses"] --> LC["livecore<br/>decodes"]
    T["«artifact»<br/>live_table.h<br/>from definitions.yaml"] --> LC
    LC --> R["record.c<br/>every 50 ms"] --> F["«artifact»<br/>values.txt"]
```

| Rule | Effect |
|---|---|
| No frame since the last record | No new record: the dashboard turns `STALE` by itself |
| Times | Those of the board's clock, carried by the [packets](../../../docs/protocols/key-packets.md) |
| Queue full | Packet dropped and counted, the recorder is not slowed |

## What the board adds

| Key | Content |
|---|---|
| `link_fps` | Frames received in the last second |
| `link_age_ms` | Age of the oldest frame just decoded |
| `link_cpu0`, `link_cpu1` | Load of each core, percent |
| `link_ram_kb`, `link_uptime_min` | Least free memory since the boot; uptime |
| `link_firmware`, `link_table` | Versions of the firmware, of the decoding table |

## Same values as the NAS

At power-on, a self-test decodes 5,000 made-up frames and compares how numbers are written and read with Python's
(`core/format_cases.h`). On the laptop, `test_keylive.py` sends random frames through both decoders.

One difference remains: for a fast signal, the two may keep two neighbouring samples, because their clocks differ.
