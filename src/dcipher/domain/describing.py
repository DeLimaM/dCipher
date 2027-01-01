"""The description of a decoded trip, for the trip list and Diagnostics."""

from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime

from .analysis.fuel import ML_PER_COUNT, counter_total
from .analysis.measure_catalog import VALID_RAW
from .analysis.series import Curve
from .analysis.statistics import HOLD_CAP_SECONDS
from .decoding import DecodedTrip, request_source
from .recording import POLL_PAUSED, POLL_RESUMED, POLL_SENT_AGAIN, POLL_UNSENT, SIGNAL_DROPPED
from .signals.definitions import UNSEEN, Definitions
from .trips import (
    DROPPED,
    PAUSED,
    TRIP_MIN_KM,
    UNSENT,
    LoggedEvent,
    SignalRate,
    Silence,
    TripDescription,
    TripDiagnostics,
    TripSummary,
    kind_of,
)


def describe(trip_id: str, trip: DecodedTrip, defs: Definitions, revision: str) -> TripDescription:
    """The line of the trip in the list."""
    summary = summarize(trip)
    unseen = sorted(name for name, status in defs.statuses().items() if status == UNSEEN)
    return TripDescription(
        id=trip_id,
        started=utc_iso(trip.origin.start),
        ended=utc_iso(trip.origin.start + trip.duration_s),
        defs_version=defs.version,
        samples=trip.count,
        events=len(trip.events),
        t0=trip.first,
        t1=trip.last,
        duration_s=(trip.last or 0.0) - (trip.first or 0.0),
        **vars(summary),
        kind=kind_of(summary.distance_km, trip.count),
        seen=changing_signals(trip, unseen),
        silenced=SilenceFinder(trip).silences(),
        revision=revision,
    )


def utc_iso(ts: float) -> str:
    """ISO 8601 UTC time to the millisecond."""
    return datetime.fromtimestamp(ts, UTC).isoformat(timespec="milliseconds")


COOLANT_UNKNOWN = 215.0  # 0x5DA sends 0xFF at key-on
ECO_NAMES = {frozenset({1.0}): "eco", frozenset({2.0}): "normal"}
NOTHING: Curve = ((), ())


def summarize(trip: DecodedTrip) -> TripSummary:
    """The figures of the trip list."""
    speed = trip.samples.get("speed_can", NOTHING)
    distance = _integral_h(speed)
    fuel = _fuel_l(trip)
    modes = frozenset(trip.samples.get("eco_mode", NOTHING)[1])
    coolant = trip.samples.get("coolant_can", NOTHING)[1]
    return TripSummary(
        distance_km=distance,
        top_speed=max(speed[1], default=None),
        l100=100 * fuel / distance if fuel and distance >= TRIP_MIN_KM else None,
        eco=ECO_NAMES.get(modes, "mixed" if modes else None),
        coolant_start=next((value for value in coolant if value != COOLANT_UNKNOWN), None),
    )


def _integral_h(curve: Curve) -> float:
    """Value × hours, each value held until the next one, HOLD_CAP_SECONDS at most."""
    times, values = curve
    held = zip(times, times[1:], values, strict=False)
    return sum(value * min(after - ts, HOLD_CAP_SECONDS) for ts, after, value in held) / 3600


def _fuel_l(trip: DecodedTrip) -> float:
    """Litres used: the 66A counter first, as in the trip's statistics; the injected quantity for trips without it."""
    counts = counter_total(trip.samples.get("fuel_counter", NOTHING)[1])
    return counts * ML_PER_COUNT / 1000 if counts else _integral_h(trip.samples.get("fuel_inj_lh", NOTHING))


def changing_signals(trip: DecodedTrip, signals: Iterable[str]) -> list[str]:
    """Those of `signals` that take at least two valid values: the car fills the field."""
    return [
        name
        for name in signals
        if sum(name not in VALID_RAW or v in VALID_RAW[name] for v in set(trip.samples.get(name, NOTHING)[1])) >= 2
    ]


UNSENT_MIN_S = 5.0  # a shorter run of requests the board could not send costs a few samples: not reported
REQUEST_LENGTH = 6  # service then identifier on two bytes, in hex: what follows in a detail is not the request


class SilenceFinder:
    """Goes through the polling events of a trip.

    A request removed without ever answering is a PID the engine computer does not support: left out.
    """

    def __init__(self, trip: DecodedTrip) -> None:
        self._trip = trip
        self._t0 = trip.first or 0.0
        self._sources = {signal.source: signal.name for signal in trip.signals}
        self._names = set(self._sources.values())
        self._found: list[Silence] = []
        self._paused: dict[str, Silence] = {}  # by request
        self._unsent: Silence | None = None

    def silences(self) -> list[Silence]:
        """The silences, in the order they began."""
        for event in self._trip.events:
            self._take(event.ts, event.kind, event.detail)
        return [silence for silence in self._found if _is_reported(silence)]

    def _take(self, ts: float, kind: str, detail: str) -> None:
        at = round(ts - self._t0, 1)
        if kind == SIGNAL_DROPPED:
            signal = self._polled_signal(detail)
            if signal is not None and self._answered_before(signal, ts):
                self._found.append(Silence(DROPPED, detail, signal, at))
        elif kind == POLL_UNSENT:
            self._unsent = Silence(UNSENT, None, None, at)
            self._found.append(self._unsent)
        elif kind == POLL_SENT_AGAIN:
            if self._unsent is not None:
                self._unsent.end = at
                self._unsent = None
        elif kind == POLL_PAUSED:
            request = detail[:REQUEST_LENGTH]
            self._paused[request] = Silence(PAUSED, request, self._polled_signal(request), at)
            self._found.append(self._paused[request])
        elif kind == POLL_RESUMED and (paused := self._paused.pop(detail[:REQUEST_LENGTH], None)) is not None:
            paused.end = at

    def _answered_before(self, signal: str, ts: float) -> bool:
        times = self._trip.samples.get(signal, NOTHING)[0]
        return bool(times) and times[0] < ts

    def _polled_signal(self, detail: str) -> str | None:
        """The polled signal an event is about. The board writes the request, the laptop's poller the signal's name."""
        if detail in self._names:
            return detail
        try:
            request = bytes.fromhex(detail[:REQUEST_LENGTH])
        except ValueError:  # a signal that the definitions no longer have
            return None
        if len(request) < REQUEST_LENGTH // 2:
            return None
        return self._sources.get(request_source(request[0], int.from_bytes(request[1:], "big")))


def _is_reported(silence: Silence) -> bool:
    return silence.kind != UNSENT or silence.end is None or silence.end - silence.start >= UNSENT_MIN_S


MAX_EVENTS = 300  # listed in Diagnostics, the latest first


def diagnose(trip: DecodedTrip) -> TripDiagnostics:
    """Events, unanswered requests and recording rates."""
    t0 = trip.first or 0.0
    latest = trip.events[: -MAX_EVENTS - 1 : -1]
    return TripDiagnostics(
        counts=dict(Counter(event.kind for event in trip.events)),
        misses=dict(Counter(event.detail for event in trip.events if event.kind == "miss")),
        events=[LoggedEvent(round(event.ts - t0, 1), event.kind, event.detail) for event in latest],
        rates=[_rate(name, times) for name, (times, _) in sorted(trip.samples.items())],
    )


def _rate(signal: str, times: Sequence[float]) -> SignalRate:
    span = times[-1] - times[0]
    return SignalRate(signal, len(times), len(times) / span if span > 0 else None)
