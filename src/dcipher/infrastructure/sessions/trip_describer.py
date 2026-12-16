"""The descriptions of the trip files."""

import hashlib
import sqlite3
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from ...domain.signals.definitions import UNSEEN, Definitions
from ...domain.trip.silence import Silence
from ...domain.trip.trip_description import TripDescription
from ..tripcache.description_store import DescriptionStore
from .silence_finder import SilenceFinder
from .summary_reader import SummaryReader
from .trip_database import TripDatabase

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
