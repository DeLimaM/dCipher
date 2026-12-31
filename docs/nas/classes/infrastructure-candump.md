# Package `infrastructure/candump`

Recordings as text: those of the laptop. Format: [`trip-format.md`](../../protocols/trip-format.md#candump).

```mermaid
%% uml packages TB: infrastructure/candump
flowchart TB
    domain_recording["«package»<br/><b>domain::recording</b>"]
    infrastructure_candump["«package»<br/><b>infrastructure::candump</b>"]
    infrastructure_candump -. «import» .-> domain_recording
```

## Contents

```mermaid
%% uml classes LR: LogReader infrastructure/candump.py | TripFrame TripEvent
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class LogReader {
        +start: float
    }
    class infrastructure_candump["candump"] {
        <<module>>
        +frame_line(ts, iface, can_id, data, extended, remote) str
        +event_line(ts, kind, detail) str
        +write_log(out, records, iface)
    }
    class TripFrame["domain::recording::TripFrame"]
    class TripEvent["domain::recording::TripEvent"]
    LogReader ..> TripFrame : «create»
    LogReader ..> TripEvent : «create»
    infrastructure_candump ..> TripFrame : «use»
```
