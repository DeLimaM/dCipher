# Package `application/trips`

From the archive to the files of the trips. Sequence: [`reception.md`](../../reception.md#making-the-trips).

```mermaid
%% uml packages TB: application/trips
flowchart TB
    application_answers["«package»<br/><b>application::answers</b>"]
    application_trips["«package»<br/><b>application::trips</b>"]
    domain_analysis["«package»<br/><b>domain::analysis</b>"]
    domain_cutting["«package»<br/><b>domain::cutting</b>"]
    domain_dating["«package»<br/><b>domain::dating</b>"]
    domain_decoding["«package»<br/><b>domain::decoding</b>"]
    domain_describing["«package»<br/><b>domain::describing</b>"]
    domain_signals["«package»<br/><b>domain::signals</b>"]
    domain_trips["«package»<br/><b>domain::trips</b>"]
    application_trips -. «import» .-> application_answers
    application_trips -. «import» .-> domain_analysis
    application_trips -. «import» .-> domain_cutting
    application_trips -. «import» .-> domain_dating
    application_trips -. «import» .-> domain_decoding
    application_trips -. «import» .-> domain_describing
    application_trips -. «import» .-> domain_signals
    application_trips -. «import» .-> domain_trips
```

## From the archive to the trips

```mermaid
%% uml classes TB: ArchiveToTrips CutState Archive CutLedger ClockRepository | ArchiveCutter TripMaker ArchiveStore CutLedgerFolder ClockCalibrationFile
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class ArchiveToTrips {
        +run(card: str)
    }
    class CutState {
        +resume: ResumePoint | None
        +names: dict[str, str]
    }
    class Archive {
        <<interface>>
        +captures(card, since) Sequence[ArchivedCapture]
    }
    class CutLedger {
        <<interface>>
        +read(card: str) CutState
        +save(card: str, state: CutState)
    }
    class ClockRepository {
        <<interface>>
        +read() ClockCalibration
        +save(calibration: ClockCalibration)
    }
    class ArchiveCutter["domain::cutting::ArchiveCutter"]
    class TripMaker
    class ArchiveStore["infrastructure::archive::ArchiveStore"]
    class CutLedgerFolder["infrastructure::ledger::CutLedgerFolder"]
    class ClockCalibrationFile["infrastructure::board::ClockCalibrationFile"]
    ArchiveToTrips ..> CutState : «create»
    ArchiveToTrips --> "1" Archive : -archive
    ArchiveToTrips --> "1" CutLedger : -ledger
    ArchiveToTrips --> "1" ClockRepository : -clock
    ArchiveToTrips ..> ArchiveCutter : «create»
    ArchiveToTrips --> "1" TripMaker : -maker
    CutLedgerFolder ..> CutState : «create»
    CutLedger <|.. CutLedgerFolder
    ClockRepository <|.. ClockCalibrationFile
```

## Making a trip

```mermaid
%% uml classes TB: TripMaker MadeTrip Recording RenderedAnswer application/trips.py | TripDescription DecodedTrip TripTotals
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction TB
    class TripMaker {
        -render: Callable[[TripDescription, DecodedTrip], dict[str, RenderedAnswer]]
        +make(trip_id, recording) DecodedTrip
        +keep(trip_id: str, decoded: DecodedTrip)
    }
    class MadeTrip
    class Recording {
        +origin: TripOrigin
        +records: Iterable[DatedRecord]
    }
    class RenderedAnswer {
        +etag: str
        +compressed: bytes
    }
    class application_trips["trips"] {
        <<module>>
        +overview_of(trips, library) AllTrips
        +free_name(start, library) str
    }
    class TripDescription["domain::trips::TripDescription"]
    class DecodedTrip["domain::decoding::DecodedTrip"]
    class TripTotals["domain::analysis::TripTotals"]
    TripMaker ..> MadeTrip : «create»
    TripMaker ..> TripTotals : «use»
    MadeTrip --> "*" RenderedAnswer : +answers
    MadeTrip --> "1" TripDescription : +description
    MadeTrip --> "1" DecodedTrip : +decoded
    MadeTrip --> "0..1" TripTotals : +totals
    application_trips ..> TripDescription : «use»
    application_trips ..> TripTotals : «use»
    TripMaker ..> Recording : «use»
```

## The trips on disk

```mermaid
%% uml classes LR: TripLibrary | TripFolder TripList
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class TripLibrary {
        <<interface>>
        +holds(trip_id: str) bool
        +keep_recording(trip_id, span) Recording | None
        +remove(trip_id: str)
        +recording(trip_id: str) Recording
        +to_make() list[str]
        +save(trip: MadeTrip)
        +all() TripList
        +totals(trip) TripTotals | None
        +content(trip_id: str) DecodedTrip
        +answer(trip, kind) RenderedAnswer | None
        +overview(trips) RenderedAnswer | None
        +overview_of_another_version() RenderedAnswer | None
        +save_overview(trips, answer)
    }
    class TripFolder["infrastructure::library::TripFolder"]
    class TripList["domain::trips::TripList"]
    TripLibrary <|.. TripFolder
    TripLibrary ..> TripList : «use»
```
