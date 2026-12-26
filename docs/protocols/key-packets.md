# Raw bus to the MediaNav key

The recorder hands every frame to the [key](../../firmware/components/key/README.md), which decodes them for the head unit.
Format: `firmware/components/buslink/include/buslink.h`.

```mermaid
sequenceDiagram
    participant R as Recorder
    participant Q as Queue, 32 packets
    participant K as Key
    loop each frame
        R->>R: adds it to the packet
    end
    R->>Q: packet full, or 25 ms old
    Q->>K: packet
    Note over K: counts gaps, decodes
```

The recorder never waits: a packet the queue cannot take is lost for the key alone, the archive has it.

| Packet | Size | Field |
|---|---|---|
| Header | 4 | `DCB2` |
| | 4 | Number of the packet: a gap is a lost packet |
| | 4 | Number of its first frame: a gap is lost frames |
| | 4 | Uptime at that frame, ms |
| | 1 | Number of frames |
| Each frame | 2 | Offset, ms |
| | 2 | `identifier << 4`, length |
| | 0 to 8 | Data |

At most 1,470 bytes, about 120 frames.

## Status field `key`

Sent only while no head unit uses the key, like everything sent to the NAS.

| Fields | Content |
|---|---|
| `mounts`, `suspends` | USB events of this boot |
| `reads`, `late`, `interval_max_ms` | Reads of the record; intervals over 500 ms; the longest |
| `saves`, `save_max_ms` | Reads of the dashboard's log by the key |
| `packets`, `lost_packets`, `queue_full` | Received, lost |
| `frames`, `records`, `formula_errors`, `selftest_bad` | Decoding |
| `stack_free`, `psram_free`, `psram_min` | Memory left, bytes |
