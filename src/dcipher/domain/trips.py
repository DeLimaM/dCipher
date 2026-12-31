"""The recorded trips, as the dashboard lists and describes them."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import NamedTuple

PAUSED, DROPPED, UNSENT = "paused", "dropped", "unsent"


@dataclass
class Silence:
    """Polling that worked in a trip, then went silent: times in seconds since the start of the trip.

    - `paused`: a request that had answered, paused by the board until it answers again;
    - `dropped`: a request removed for the rest of the trip after it had answered;
    - `unsent`: the board's CAN driver refused every request (no `request`, no `signal`).
    """

    kind: str
    request: str | None
    signal: str | None
    start: float
    end: float | None = None  # None: until the end of the trip

    def to_json(self) -> dict[str, object]:
        """The form the browser reads."""
        return {
            "kind": self.kind,
            "request": self.request,
            "signal": self.signal,
            "from": self.start,
            "to": self.end,
        }


@dataclass(frozen=True)
class TripSummary:
    """Distance, top speed, consumption, driving mode and coolant temperature at the start."""

    distance_km: float
    top_speed: float | None
    l100: float | None
    eco: str | None
    coolant_start: float | None


TRIP_MIN_KM = 0.2  # below that: stationary test or manoeuvre, not a trip
TRIP, STOPPED, EMPTY = "trip", "stopped", "empty"


@dataclass(frozen=True)
class TripDescription:
    """A line of the trip list."""

    id: str
    started: str
    ended: str
    defs_version: str
    samples: int
    events: int
    t0: float | None
    t1: float | None
    duration_s: float
    distance_km: float
    top_speed: float | None
    l100: float | None
    eco: str | None
    coolant_start: float | None
    kind: str
    seen: list[str]  # signals the definitions call `unseen` and that this trip fills
    silenced: list[Silence]
    revision: str  # identifies the content of the trip, and the code and definitions that made it

    @property
    def start(self) -> float:
        """Time of the first sample, 0 without any."""
        return self.t0 or 0.0

    @property
    def end(self) -> float:
        """Time of the last sample, 0 without any."""
        return self.t1 or 0.0

    def window(self, from_s: float | None, to_s: float | None) -> tuple[float, float]:
        """Start and end of a part of the trip, given in seconds since its start and kept inside it; None: no bound."""
        start = self.start + (from_s or 0.0)
        end = self.start + (self.end - self.start if to_s is None else to_s)
        return max(start, self.start), min(max(end, start), self.end)

    def to_json(self) -> dict[str, object]:
        """The form the browser reads."""
        return {**vars(self), "silenced": [silence.to_json() for silence in self.silenced]}


def kind_of(distance_km: float, samples: int) -> str:
    """A trip, a stationary recording, or nothing."""
    if distance_km >= TRIP_MIN_KM:
        return TRIP
    return STOPPED if samples else EMPTY


class TripList:
    """Trips, newest first."""

    def __init__(self, trips: Iterable[TripDescription]) -> None:
        self._trips = tuple(sorted(trips, key=lambda trip: trip.started, reverse=True))

    def __iter__(self) -> Iterator[TripDescription]:
        return iter(self._trips)

    def __len__(self) -> int:
        return len(self._trips)

    def find(self, session_id: str) -> TripDescription | None:
        """The trip with this identifier, if any."""
        return next((trip for trip in self._trips if trip.id == session_id), None)

    def driven(self) -> TripList:
        """What the All trips tab adds up: stationary tests left out."""
        return TripList(trip for trip in self._trips if trip.kind == TRIP)


class RecordedSignal(NamedTuple):
    """Name, label, unit and source of a signal."""

    name: str
    label: str
    unit: str
    source: str


class SignalRate(NamedTuple):
    """Number of samples of a signal, and samples per second (None for a single instant)."""

    name: str
    samples: int
    rate: float | None


@dataclass(frozen=True)
class LoggedEvent:
    """An event of a trip, `t` seconds after its start."""

    t: float
    kind: str
    detail: str | None


@dataclass(frozen=True)
class TripDiagnostics:
    """Events of a trip, unanswered requests, and how often each signal was recorded."""

    counts: dict[str, int]  # events of each kind
    misses: dict[str, int]  # unanswered requests, per signal
    events: list[LoggedEvent]  # the latest first
    rates: list[SignalRate]


@dataclass(frozen=True)
class CatalogEntry:
    """Label and unit of the current definitions, source of the recording, and status: `unverified`, `unseen`, none."""

    name: str
    label: str
    unit: str
    source: str
    status: str

    def to_json(self) -> dict[str, object]:
        """The form the browser reads."""
        return dict(vars(self))
