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
    """A line of the trip list: one version of one trip."""

    id: str
    file: str
    redecoded: bool  # recomputed from the raw log with other definitions
    started: str
    ended: str | None
    iface: str | None
    mode: str | None
    vin: str | None
    defs_version: str
    samples: int
    events: int
    t0: float | None
    t1: float | None
    duration_s: float
    incomplete: bool  # being received, or a recording cut off before its end
    distance_km: float
    top_speed: float | None
    l100: float | None
    eco: str | None
    coolant_start: float | None
    kind: str
    seen: list[str]  # signals the definitions call `unseen` and that this trip fills
    silenced: list[Silence]
    stamp: str  # changes if the file changes: identifies this version of the trip
    raw_path: str | None = None
    stale_defs: bool = False  # decoded with other definitions than the current ones

    @property
    def start(self) -> float:
        """Time of the first sample, 0 without any."""
        return self.t0 or 0.0

    @property
    def end(self) -> float:
        """Time of the last sample, 0 without any."""
        return self.t1 or 0.0

    @property
    def version(self) -> tuple[str, str]:
        """Identifies the content of the trip."""
        return self.file, self.stamp

    def window(self, from_s: float | None, to_s: float | None) -> tuple[float, float]:
        """Start and end of a part of the trip, given in seconds since its start and kept inside it; None: no bound."""
        start = self.start + (from_s or 0.0)
        end = self.start + (self.end - self.start if to_s is None else to_s)
        return max(start, self.start), min(max(end, start), self.end)

    @staticmethod
    def kind_of(distance_km: float, samples: int) -> str:
        """A trip, a stationary recording, or nothing."""
        if distance_km >= TRIP_MIN_KM:
            return TRIP
        return STOPPED if samples else EMPTY

    def to_json(self) -> dict[str, object]:
        """The form the browser reads, also kept on disk."""
        return {**vars(self), "silenced": [silence.to_json() for silence in self.silenced]}


class TripList:
    """Trips, newest first, one version of each."""

    def __init__(self, trips: Iterable[TripDescription]) -> None:
        self._trips = tuple(trips)

    @classmethod
    def of_versions(cls, versions: Iterable[TripDescription]) -> TripList:
        """One version per trip: incomplete, else recomputed, else original."""
        by_id: dict[str, list[TripDescription]] = {}
        for version in versions:
            by_id.setdefault(version.id, []).append(version)
        return cls(sorted(map(cls._chosen, by_id.values()), key=lambda trip: trip.started or "", reverse=True))

    @staticmethod
    def _chosen(versions: list[TripDescription]) -> TripDescription:
        incomplete = [version for version in versions if version.incomplete]
        redecoded = [version for version in versions if version.redecoded]
        return (incomplete or redecoded or versions)[0]

    def __iter__(self) -> Iterator[TripDescription]:
        return iter(self._trips)

    def __len__(self) -> int:
        return len(self._trips)

    def find(self, session_id: str) -> TripDescription | None:
        """The trip with this identifier, if any."""
        return next((trip for trip in self._trips if trip.id == session_id), None)

    def complete(self) -> TripList:
        """The trips and tests that receive nothing more."""
        return TripList(trip for trip in self._trips if not trip.incomplete)

    def finished(self) -> TripList:
        """What the All trips tab adds up: the complete trips, not stationary tests."""
        return TripList(trip for trip in self.complete() if trip.kind == TRIP)


class RecordedSignal(NamedTuple):
    """Name, label, unit and source of a signal, as written with the trip."""

    name: str
    label: str | None
    unit: str | None
    source: str | None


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
