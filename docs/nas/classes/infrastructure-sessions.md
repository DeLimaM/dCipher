# Package `infrastructure/sessions`

One SQLite database and one raw log per trip.

```mermaid
%% uml packages LR: infrastructure/sessions
flowchart LR
    application_answers["«package»<br/><b>application::answers</b>"]
    domain_analysis["«package»<br/><b>domain::analysis</b>"]
    domain_dating["«package»<br/><b>domain::dating</b>"]
    domain_recording["«package»<br/><b>domain::recording</b>"]
    domain_signals["«package»<br/><b>domain::signals</b>"]
    domain_trips["«package»<br/><b>domain::trips</b>"]
    infrastructure_sessions["«package»<br/><b>infrastructure::sessions</b>"]
    infrastructure_tripcache["«package»<br/><b>infrastructure::tripcache</b>"]
    infrastructure_tripformat["«package»<br/><b>infrastructure::tripformat</b>"]
    infrastructure_sessions -. «import» .-> application_answers
    infrastructure_sessions -. «import» .-> domain_analysis
    infrastructure_sessions -. «import» .-> domain_dating
    infrastructure_sessions -. «import» .-> domain_recording
    infrastructure_sessions -. «import» .-> domain_signals
    infrastructure_sessions -. «import» .-> domain_trips
    infrastructure_sessions -. «import» .-> infrastructure_tripcache
    infrastructure_sessions -. «import» .-> infrastructure_tripformat
```

## Publishing a trip

```mermaid
%% uml classes LR: SessionFolder infrastructure/sessions/decoding.py DecodedTrip | TripReader FrameRecorder
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class SessionFolder {
        +path: Path
        +holds(session_id: str) bool
        +publish(session_id, built, truncated, when) ClockReading | None
    }
    class infrastructure_sessions_decoding["sessions::decoding"] {
        <<module>>
        +decode_trip(defs, trip_file, truncated, when, found)
    }
    class DecodedTrip {
        +clock_reading: ClockReading | None
        +duration_s: float
    }
    class TripReader["infrastructure::tripformat::TripReader"]
    class FrameRecorder
    SessionFolder ..> infrastructure_sessions_decoding : «use»
    SessionFolder ..> DecodedTrip : «create»
    infrastructure_sessions_decoding ..> TripReader : «create»
    infrastructure_sessions_decoding ..> FrameRecorder : «create»
```

## Writing each frame

```mermaid
%% uml classes TB: FrameRecorder RawLog RawFrame SessionDb infrastructure/sessions/recording.py | Decoder PassiveIsoTp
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
        +add(samples, events)
        +commit()
        +suspend()
        +close(ended_utc: str | None)
    }
    class infrastructure_sessions_recording["sessions::recording"] {
        <<module>>
        +read_raw_log(path: Path) Iterator[RawFrame]
        +utc_iso(ts: float | None) str
    }
    class Decoder["domain::signals::Decoder"]
    class PassiveIsoTp["domain::signals::PassiveIsoTp"]
    FrameRecorder --> "0..1" RawLog : +raw
    FrameRecorder --> "1" SessionDb : +db
    FrameRecorder *--> "1" Decoder : +decoder
    FrameRecorder *--> "1" PassiveIsoTp : +isotp
    SessionDb ..> infrastructure_sessions_recording : «use»
    infrastructure_sessions_recording ..> RawFrame : «use»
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
    class TripList["domain::trips::TripList"]
    class TripSeries["domain::analysis::TripSeries"]
    SqliteTripRepository *--> "1" SeriesCache : -memory
    SqliteTripRepository ..> TripDatabase : «create»
    SqliteTripRepository --> "1" TripDescriber : -describer
    SqliteTripRepository --> "1" SeriesStore : -store
    SqliteTripRepository ..> TripList : «use»
    SqliteTripRepository ..> TripSeries : «create»
    SeriesCache *--> "*" TripSeries : -series
    TripDatabase ..> SessionHeader : «create»
    TripDescriber ..> TripDatabase : «create»
```

## Describing a trip for the list

```mermaid
%% uml classes TB: TripDescriber infrastructure/sessions/describing.py SilenceFinder | DescriptionStore TripDescription TripSummary Silence
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class TripDescriber {
        +describe(path: Path) TripDescription | None
    }
    class infrastructure_sessions_describing["sessions::describing"] {
        <<module>>
        +read_summary(db: TripDatabase) TripSummary
        +changing_signals(db, signals) list[str]
    }
    class SilenceFinder {
        +silences() list[Silence]
    }
    class DescriptionStore["infrastructure::tripcache::DescriptionStore"]
    class TripDescription["domain::trips::TripDescription"]
    class TripSummary["domain::trips::TripSummary"]
    class Silence["domain::trips::Silence"]
    TripDescriber ..> infrastructure_sessions_describing : «use»
    TripDescriber --> "1" DescriptionStore : -store
    TripDescriber --> "*" TripDescription : -described
    infrastructure_sessions_describing ..> SilenceFinder : «create»
    infrastructure_sessions_describing ..> TripSummary : «create»
    SilenceFinder --> "*" Silence : -found
    SilenceFinder --> "*" Silence : -paused
    SilenceFinder --> "0..1" Silence : -unsent
```
