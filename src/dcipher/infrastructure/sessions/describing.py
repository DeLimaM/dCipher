"""What is known about a trip without reading all its measures."""

import hashlib
import sqlite3
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from ...domain.analysis.fuel import ML_PER_COUNT, CounterRate
from ...domain.analysis.measure_catalog import VALID_RAW
from ...domain.recording import POLL_PAUSED, POLL_RESUMED, POLL_SENT_AGAIN, POLL_UNSENT, SIGNAL_DROPPED
from ...domain.signals.definitions import UNSEEN, Definitions
from ...domain.trips import DROPPED, PAUSED, TRIP_MIN_KM, UNSENT, Silence, TripDescription, TripSummary
from ..tripcache import DescriptionStore
from .trip_database import TripDatabase

POLLING_EVENTS = (SIGNAL_DROPPED, POLL_PAUSED, POLL_RESUMED, POLL_UNSENT, POLL_SENT_AGAIN)
UNSENT_MIN_S = 5.0  # a shorter run of requests the board could not send costs a few samples: not reported
REQUEST_LENGTH = 6  # service then identifier on two bytes, in hex: what follows in a detail is not the request


class SilenceFinder:
    """Goes through the polling events of one trip, from its start `t0`.

    A request removed without ever answering is a PID the engine computer does not support: left out.
    """

    def __init__(self, db: TripDatabase, t0: float) -> None:
        self._db = db
        self._t0 = t0
        self._names = {signal.name for signal in db.signals()}
        self._found: list[Silence] = []
        self._paused: dict[str, Silence] = {}  # by request
        self._unsent: Silence | None = None

    def silences(self) -> list[Silence]:
        """The silences, in the order they began."""
        for ts, kind, detail in self._db.events_of(POLLING_EVENTS):
            self._take(ts, kind, detail or "")
        return [silence for silence in self._found if self._is_reported(silence)]

    def _take(self, ts: float, kind: str, detail: str) -> None:
        at = round(ts - self._t0, 1)
        if kind == SIGNAL_DROPPED:
            signal = self._polled_signal(detail)
            if signal is not None and self._db.has_sample_before(signal, ts):
                self._found.append(Silence(DROPPED, detail, signal, at))
        elif kind == POLL_UNSENT:
            self._unsent = Silence(UNSENT, None, None, at)
            self._found.append(self._unsent)
        elif kind == POLL_SENT_AGAIN:
            if self._unsent is not None:
                self._unsent.end = at
                self._unsent = None
        else:
            self._pause_or_resume(at, kind, detail[:REQUEST_LENGTH])

    def _pause_or_resume(self, at: float, kind: str, request: str) -> None:
        if kind == POLL_PAUSED:
            self._paused[request] = Silence(PAUSED, request, self._polled_signal(request), at)
            self._found.append(self._paused[request])
        elif request in self._paused:
            self._paused.pop(request).end = at

    def _polled_signal(self, detail: str) -> str | None:
        """The polled signal an event is about. The board writes the request, the laptop's poller the signal's name."""
        if detail in self._names:
            return detail
        if len(detail) < REQUEST_LENGTH:
            return None
        service, ident = detail[:2].upper(), detail[2:REQUEST_LENGTH].upper()
        return self._db.signal_of_source(f"{service}:{ident[2:] if service == '01' else ident}")  # as SessionDb writes

    @staticmethod
    def _is_reported(silence: Silence) -> bool:
        return silence.kind != UNSENT or silence.end is None or silence.end - silence.start >= UNSENT_MIN_S


COOLANT_UNKNOWN = 215.0  # 0x5DA sends 0xFF at key-on
ECO_NAMES = {frozenset({1.0}): "eco", frozenset({2.0}): "normal"}


class SummaryReader:
    """Sums up a trip without loading its measures."""

    def __init__(self, db: TripDatabase) -> None:
        self._db = db

    def summary(self) -> TripSummary:
        """What the trip list shows."""
        distance, top_speed = self._db.integral("speed_can")
        distance = distance or 0.0
        fuel = self._fuel_l()
        modes = frozenset(value for _, value in self._db.distinct_values(["eco_mode"]))
        return TripSummary(
            distance_km=distance,
            top_speed=top_speed,
            l100=100 * fuel / distance if fuel and distance >= TRIP_MIN_KM else None,
            eco=ECO_NAMES.get(modes, "mixed" if modes else None),
            coolant_start=next((value for value in self._db.values("coolant_can") if value != COOLANT_UNKNOWN), None),
        )

    def changing(self, signals: list[str]) -> list[str]:
        """Those of `signals` that take at least two valid values: the car fills the field."""
        values: dict[str, set[float]] = {}
        for signal, value in self._db.distinct_values(signals):
            if signal not in VALID_RAW or value in VALID_RAW[signal]:
                values.setdefault(signal, set()).add(value)
        return sorted(signal for signal, found in values.items() if len(found) >= 2)

    def _fuel_l(self) -> float | None:
        """Litres used: the 66A counter first, as in the trip's statistics; the injected quantity for trips without
        it."""
        counts = CounterRate.total(list(self._db.values("fuel_counter")))
        return counts * ML_PER_COUNT / 1000 if counts else self._db.integral("fuel_inj_lh")[0]


REDECODED_MARK = ".redecode."
Stamp = tuple[float, int]  # date and size


class TripDescriber:
    """Describes a trip file, and reads it again only when it changes."""

    def __init__(self, defs: Definitions | None, store: DescriptionStore) -> None:
        self._defs = defs
        self._store = store
        self._described: dict[Path, tuple[Stamp, TripDescription]] = {}
        # A description lists the `unseen` signals a trip fills: it depends on which signals are `unseen`.
        statuses = defs.statuses() if defs else {}
        self._unseen = sorted(name for name, status in statuses.items() if status == UNSEEN)
        self._unseen_key = hashlib.sha256(",".join(self._unseen).encode()).hexdigest()[:8]

    def describe(self, path: Path) -> TripDescription | None:
        """The description of the trip, None if the file is not a readable trip."""
        stamp = self._stamp(path)
        known = self._described.get(path)
        if known is not None and known[0] == stamp:
            return known[1]
        description = self._stored_or_read(path, stamp)
        if description is None:
            return None
        description = self._with_context(path, description)
        self._described[path] = (stamp, description)
        return description

    def _stored_or_read(self, path: Path, stamp: Stamp) -> TripDescription | None:
        version = f"{stamp[0]}-{stamp[1]}"
        key = f"{version}/{self._unseen_key}"
        description = self._store.find(path.name, key)  # never an incomplete trip: those are not stored
        if description is None:
            description = self._read(path, version)
            if description is not None and not description.incomplete:
                self._store.save(path.name, key, description)
        return description

    def _with_context(self, path: Path, description: TripDescription) -> TripDescription:
        """Adds what depends on the folder and the definitions, not on the trip file."""
        raw = path.with_name(f"{description.id}.log")
        stale = self._defs is not None and description.defs_version != self._defs.version
        return replace(description, raw_path=str(raw) if raw.exists() else None, stale_defs=stale)

    def _read(self, path: Path, stamp: str) -> TripDescription | None:
        session_id = path.name.split(".", 1)[0]
        try:
            with TripDatabase(path) as db:
                header = db.header()
                samples, first, last = db.extent()
                events = db.event_count()
                reader = SummaryReader(db)
                summary, seen = reader.summary(), reader.changing(self._unseen)
            silenced = self._silences(path, session_id, first or 0.0)
        except sqlite3.Error:
            return None
        if header is None:
            return None
        started = datetime.fromisoformat(header.started_utc).timestamp() if header.started_utc else None
        t0 = first if first is not None else started
        t1 = last if last is not None else started
        return TripDescription(
            id=session_id,
            file=path.name,
            redecoded=REDECODED_MARK in path.name,
            started=header.started_utc,
            ended=header.ended_utc,
            iface=header.iface,
            mode=header.mode,
            vin=header.vin,
            defs_version=header.defs_version,
            samples=samples,
            events=events,
            t0=t0,
            t1=t1,
            duration_s=max((t1 or 0) - (t0 or 0), 0),
            incomplete=not header.ended_utc,
            **vars(summary),
            kind=TripDescription.kind_of(summary.distance_km, samples),
            seen=seen,
            silenced=silenced,
            stamp=stamp,
        )

    @staticmethod
    def _silences(path: Path, session_id: str, t0: float) -> list[Silence]:
        """Polling events are only in the original session, not in a recomputation."""
        original = path.with_name(f"{session_id}.sqlite")
        with TripDatabase(original if original.exists() else path) as db:
            return SilenceFinder(db, t0).silences()

    @staticmethod
    def _stamp(path: Path) -> Stamp:
        """Date of the file, size with its WAL: reading a database touches the WAL's date."""
        file = path.stat()
        wal = path.with_name(path.name + "-wal")
        return file.st_mtime, file.st_size + (wal.stat().st_size if wal.exists() else 0)
