# Probe of the key (`core/probe.c`)

What the board sees of the unit, in `report.txt`: enough to judge a drive afterwards.

```mermaid
stateDiagram-v2
    state "Reads on time" as Good
    state "Interval over 500 ms" as Late
    state "Criterion met" as Met
    [*] --> Good: first read
    Good --> Late: unit late
    Late --> Good: counted, starts from 0
    Good --> Met: 600 s without one, no read error in the log
```

| Part of the report | Content |
|---|---|
| Reads of the record | Intervals by length, longest one, records skipped or read twice |
| USB | Mount, unmount, suspend, resume, with their times |
| Log of the dashboard | [Lines it counts](../../../contract/README.md#ulc2_recoverylog), last record shown, states, read failures |
| Raw bus | Packets and frames received, lost, refused |
| Values | Frames decoded, records written, errors, self-test |

## Saves

The key reads the dashboard's log back every minute if something changed, every 10 min otherwise, and when the unit lets
go of the key. The key stalls meanwhile: an interval over 500 ms that spans a save is counted apart.

Nothing outlives a power cut: the [status sent to the NAS](../../../docs/protocols/key-packets.md#status-field-key) keeps
the counters.
