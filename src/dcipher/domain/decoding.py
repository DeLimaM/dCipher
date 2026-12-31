"""A recording turned into the samples and the events of a trip."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from operator import attrgetter

from .analysis.series import Samples, empty_curve
from .dating import VEHICLE_CLOCK, TripOrigin
from .recording import TIME_ANCHOR, ClockReading, TripEvent, TripFrame
from .signals.decoder import Decoder, Event, Sample
from .signals.definitions import OBD_CURRENT_DATA, RESPONSE_IDS, Definitions
from .signals.isotp import PassiveIsoTp
from .trips import RecordedSignal

DatedRecord = tuple[float, TripFrame | TripEvent]


@dataclass
class DecodedTrip:
    """What a trip holds: its samples by signal, its events in time order, the signals its definitions know."""

    origin: TripOrigin
    signals: list[RecordedSignal]
    samples: Samples = field(default_factory=dict)
    events: list[Event] = field(default_factory=list)
    duration_s: float = 0.0  # up to the last frame
    clock_reading: ClockReading | None = None

    @property
    def count(self) -> int:
        """Number of samples."""
        return sum(len(times) for times, _ in self.samples.values())

    @property
    def first(self) -> float | None:
        """Time of the first sample."""
        return min((times[0] for times, _ in self.samples.values()), default=None)

    @property
    def last(self) -> float | None:
        """Time of the last sample."""
        return max((times[-1] for times, _ in self.samples.values()), default=None)


def decode_trip(records: Iterable[DatedRecord], origin: TripOrigin, defs: Definitions) -> DecodedTrip:
    """The trip drawn from `records`, in time order."""
    trip = DecodedTrip(origin, recorded_signals(defs))
    decoder, isotp = Decoder(defs), PassiveIsoTp(RESPONSE_IDS)
    curves = {signal.name: empty_curve() for signal in trip.signals}

    def keep(samples: list[Sample], events: list[Event]) -> None:
        for sample in samples:
            times, values = curves[sample.signal]
            times.append(sample.ts)
            values.append(sample.value)
        trip.events += events

    for ts, record in records:
        if isinstance(record, TripEvent):
            if record.kind != TIME_ANCHOR:
                trip.events.append(Event(ts, record.kind, record.detail))
            continue
        trip.duration_s = ts - origin.start
        if trip.clock_reading is None:
            trip.clock_reading = record.clock_reading
        payload = isotp.feed(record.can_id, record.data)
        if payload is not None:
            keep(*decoder.decode(ts, payload))
        keep(*decoder.decode_broadcast(ts, record.can_id, record.data))
    trip.samples = {name: curve for name, curve in curves.items() if curve[0]}
    trip.events += _remarks(origin, trip.duration_s)
    trip.events.sort(key=attrgetter("ts"))
    return trip


def _remarks(origin: TripOrigin, duration_s: float) -> list[Event]:
    """What the reader of the trip must know about its end and its date."""
    remarks = []
    if origin.truncated:
        remarks.append(Event(origin.start + duration_s, "truncated_trip", "last record cut"))
    if origin.approximate:
        remarks.append(Event(origin.start, "time_approx", "board restarted since the trip: approximate time"))
    if origin.source == VEHICLE_CLOCK:
        remarks.append(Event(origin.start, "time_vehicle_clock", "date drawn from the vehicle minute counter"))
    return remarks


def recorded_signals(defs: Definitions) -> list[RecordedSignal]:
    """Every signal of the definitions; its source tells where the car gives it: a request, a formula, a frame."""
    return [
        *(RecordedSignal(s.name, s.label, s.unit, request_source(s.service, s.ident)) for s in defs.signals),
        *(RecordedSignal(d.name, d.label, d.unit, f"derived:{d.formula.text}") for d in defs.derived),
        *(RecordedSignal(b.name, b.label, b.unit, f"can:{b.can_id:03X}:{b.formula.text}") for b in defs.broadcast),
    ]


def request_source(service: int, ident: int) -> str:
    """How the source of a polled signal is written: `01:0C`, `22:2002`."""
    return f"{service:02X}:{ident:0{2 if service == OBD_CURRENT_DATA else 4}X}"
