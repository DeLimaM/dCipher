"""What is known about a trip without reading its measures."""

from dataclasses import dataclass

from .silence import Silence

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
