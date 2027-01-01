# Package `domain/describing`

The description of a trip for the list and the Diagnostics page, drawn from its samples and events.

```mermaid
%% uml packages TB: domain/describing
flowchart TB
    domain_analysis["«package»<br/><b>domain::analysis</b>"]
    domain_decoding["«package»<br/><b>domain::decoding</b>"]
    domain_describing["«package»<br/><b>domain::describing</b>"]
    domain_recording["«package»<br/><b>domain::recording</b>"]
    domain_signals["«package»<br/><b>domain::signals</b>"]
    domain_trips["«package»<br/><b>domain::trips</b>"]
    domain_describing -. «import» .-> domain_analysis
    domain_describing -. «import» .-> domain_decoding
    domain_describing -. «import» .-> domain_recording
    domain_describing -. «import» .-> domain_signals
    domain_describing -. «import» .-> domain_trips
```

## Contents

```mermaid
%% uml classes LR: domain/describing.py SilenceFinder | TripDescription TripSummary TripDiagnostics Silence SignalRate
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class domain_describing["describing"] {
        <<module>>
        +describe(trip_id, trip, defs, revision) TripDescription
        +utc_iso(ts: float) str
        +summarize(trip: DecodedTrip) TripSummary
        +changing_signals(trip, signals) list[str]
        +diagnose(trip: DecodedTrip) TripDiagnostics
    }
    class SilenceFinder {
        +silences() list[Silence]
    }
    class TripDescription["domain::trips::TripDescription"]
    class TripSummary["domain::trips::TripSummary"]
    class TripDiagnostics["domain::trips::TripDiagnostics"]
    class Silence["domain::trips::Silence"]
    class SignalRate["domain::trips::SignalRate"]
    domain_describing ..> SilenceFinder : «create»
    domain_describing ..> TripDescription : «create»
    domain_describing ..> TripSummary : «create»
    domain_describing ..> TripDiagnostics : «create»
    domain_describing ..> SignalRate : «create»
    SilenceFinder --> "*" Silence : -found
    SilenceFinder --> "*" Silence : -paused
    SilenceFinder --> "0..1" Silence : -unsent
```
