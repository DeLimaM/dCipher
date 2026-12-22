# Package `infrastructure/sessions`

One SQLite database and one raw log per trip.

```mermaid
%% uml packages TB: infrastructure/sessions
flowchart TB
    application_ports["«package»<br/><b>application::ports</b>"]
    domain_analysis["«package»<br/><b>domain::analysis</b>"]
    domain_signals["«package»<br/><b>domain::signals</b>"]
    domain_trip["«package»<br/><b>domain::trip</b>"]
    infrastructure_sessions["«package»<br/><b>infrastructure::sessions</b>"]
    infrastructure_tripcache["«package»<br/><b>infrastructure::tripcache</b>"]
    infrastructure_tripformat["«package»<br/><b>infrastructure::tripformat</b>"]
    infrastructure_sessions -. «import» .-> application_ports
    infrastructure_sessions -. «import» .-> domain_analysis
    infrastructure_sessions -. «import» .-> domain_signals
    infrastructure_sessions -. «import» .-> domain_trip
    infrastructure_sessions -. «import» .-> infrastructure_tripcache
    infrastructure_sessions -. «import» .-> infrastructure_tripformat
```

## Publishing a trip

```mermaid
%% uml classes LR: SessionFolder TripDecoder DecodedTrip | TripReader FrameRecorder
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class SessionFolder {
        +path: Path
        +holds(session_id: str) bool
        +publish(session_id, built, truncated, when) ClockReading | None
    }
    class TripDecoder {
        +decode(trip_file, truncated, when, found)
    }
    class DecodedTrip {
        +clock_reading: ClockReading | None
        +duration_s: float
    }
    class TripReader["infrastructure::tripformat::TripReader"]
    class FrameRecorder
    SessionFolder --> "1" TripDecoder : -decoder
    SessionFolder ..> DecodedTrip : «create»
    TripDecoder ..> TripReader : «create»
    TripDecoder ..> FrameRecorder : «create»
```

## Writing each frame

```mermaid
%% uml classes TB: FrameRecorder RawLog RawFrame SessionDb | Decoder PassiveIsoTp
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class FrameRecorder {
        +iface: str
        +handle(frame: RawFrame)
        +add_events(events: Iterable[Event])
        +print_counts()
    }
    class RawLog {
        +path: Path
        +read(path: Path) Iterator[RawFrame]$
        +write(frame: RawFrame)
        +flush()
        +close()
    }
    class RawFrame {
        +ts: float
        +iface: str
        +can_id: int
        +ext: bool
        +rtr: bool
        +data: bytes
        +of_line(line: str) RawFrame | None$
        +to_line() str
    }
    class SessionDb {
        +path: Path
        +utc_iso(ts: float | None) str$
        +add(samples, events)
        +commit()
        +suspend()
        +close(ended_utc: str | None)
    }
    class Decoder["domain::signals::Decoder"]
    class PassiveIsoTp["domain::signals::PassiveIsoTp"]
    FrameRecorder --> "0..1" RawLog : +raw
    FrameRecorder --> "1" SessionDb : +db
    FrameRecorder *--> "1" Decoder : +decoder
    FrameRecorder *--> "1" PassiveIsoTp : +isotp
    RawLog ..> RawFrame : «use»
```

## Reading the trips

```mermaid
%% uml classes TB: SqliteTripRepository SeriesCache TripDatabase SessionHeader | TripDescriber SeriesStore TripList TripSeries
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class SqliteTripRepository {
        +all() TripList
        +files() set[str]
        +series(trip: TripDescription) TripSeries
        +series_once(trip) TripSeries
        +release_series()
        +store_series(trip: TripDescription) bool
        +signals(trip) list[RecordedSignal]
        +diagnostics(trip) TripDiagnostics
    }
    class SeriesCache {
        +get(version) TripSeries | None
        +put(version, series)
        +clear()
    }
    class TripDatabase {
        +path: Path
        +header() SessionHeader | None
        +extent() tuple[int, float | None, float | None]
        +event_count() int
        +integral(signal) tuple[float | None, float | None]
        +values(signal: str) Iterator[float]
        +distinct_values(signals) Iterator[tuple[str, float]]
        +signals() list[RecordedSignal]
        +signal_of_source(source: str) str | None
        +has_sample_before(signal, ts) bool
        +samples() Samples
        +events_of(kinds) list[tuple[float, str, str | None]]
        +event_counts() dict[str, int]
        +misses() dict[str, int]
        +last_events(t0: float) list[LoggedEvent]
        +sample_rates() list[SignalRate]
    }
    class SessionHeader {
        +started_utc: str
        +ended_utc: str | None
        +iface: str | None
        +mode: str | None
        +vin: str | None
        +defs_version: str
    }
    class TripDescriber
    class SeriesStore["infrastructure::tripcache::SeriesStore"]
    class TripList["domain::trip::TripList"]
    class TripSeries["domain::analysis::TripSeries"]
    SqliteTripRepository *--> "1" SeriesCache : -memory
    SqliteTripRepository ..> TripDatabase : «create»
    SqliteTripRepository --> "1" TripDescriber : -describer
    SqliteTripRepository --> "1" SeriesStore : -store
    SqliteTripRepository ..> TripList : «use»
    SqliteTripRepository ..> TripSeries : «create»
    SeriesCache *--> "*" TripSeries : -series
    TripDatabase ..> SessionHeader : «create»
    TripDatabase ..> TripSeries : «use»
    TripDescriber ..> TripDatabase : «create»
```

## Describing a trip for the list

```mermaid
%% uml classes LR: TripDescriber SummaryReader SilenceFinder | DescriptionStore TripDescription TripSummary Silence
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class TripDescriber {
        +describe(path: Path) TripDescription | None
    }
    class SummaryReader {
        +summary() TripSummary
        +changing(signals: list[str]) list[str]
    }
    class SilenceFinder {
        +silences() list[Silence]
    }
    class DescriptionStore["infrastructure::tripcache::DescriptionStore"]
    class TripDescription["domain::trip::TripDescription"]
    class TripSummary["domain::trip::TripSummary"]
    class Silence["domain::trip::Silence"]
    TripDescriber ..> SummaryReader : «create»
    TripDescriber ..> SilenceFinder : «create»
    TripDescriber --> "1" DescriptionStore : -store
    TripDescriber --> "*" TripDescription : -described
    SummaryReader ..> TripSummary : «create»
    SilenceFinder --> "*" Silence : -found
    SilenceFinder --> "*" Silence : -paused
    SilenceFinder --> "0..1" Silence : -unsent
```
