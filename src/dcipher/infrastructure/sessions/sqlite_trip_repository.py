"""The trips of a folder."""

import contextlib
import sqlite3
import threading
from collections.abc import Iterator
from pathlib import Path

from ...application.ports.unreadable_trip_error import UnreadableTripError
from ...domain.analysis.trip_series import TripSeries
from ...domain.trip.recorded_signal import RecordedSignal
from ...domain.trip.trip_description import TripDescription
from ...domain.trip.trip_diagnostics import TripDiagnostics
from ...domain.trip.trip_list import TripList
from ..tripcache.series_store import SeriesStore
from .series_cache import SeriesCache
from .trip_database import TripDatabase
from .trip_describer import TripDescriber

TRIP_FILES = "*.sqlite"


class SqliteTripRepository:
    """Reads trips kept as one SQLite file per version. Never writes to them, never opens the bus."""

    def __init__(self, root: Path, describer: TripDescriber, store: SeriesStore) -> None:
        self._root = root
        self._describer = describer
        self._store = store
        self._memory = SeriesCache()
        self._reading = threading.Lock()

    def all(self) -> TripList:
        """Every readable trip of the folder."""
        described = (self._describer.describe(path) for path in self._paths())
        return TripList.of_versions(trip for trip in described if trip is not None)

    def files(self) -> set[str]:
        """The names of the trip files."""
        return {path.name for path in self._paths()}

    def series(self, trip: TripDescription) -> TripSeries:
        """The samples of a trip, shared between requests: do not modify."""
        with self._reading:  # a page asks for several answers at once: the trip is read once, not once per answer
            found = self._memory.get(trip.version)
            if found is None:
                found = self._read_series(trip)
                self._memory.put(trip.version, found)
            return found

    def series_once(self, trip: TripDescription) -> TripSeries:
        """The samples of a trip, without taking the place of those in memory."""
        found = self._memory.get(trip.version)
        return self._read_series(trip) if found is None else found

    def release_series(self) -> None:
        """Frees the samples kept in memory."""
        self._memory.clear()

    def store_series(self, trip: TripDescription) -> bool:
        """Keeps the samples outside the database: read back several times faster."""
        return self._store.has(trip) or self._store.save(trip, self.series(trip).samples)

    def signals(self, trip: TripDescription) -> list[RecordedSignal]:
        """The signals of a trip, as recorded."""
        with self._open(trip.file) as db:
            return db.signals()

    def diagnostics(self, trip: TripDescription) -> TripDiagnostics:
        """Events, unanswered requests and recording rates of a trip."""
        # Misses and refusals come from the poller: they are only in the original session, not in a recomputation.
        original = f"{trip.id}.sqlite"
        polled = original if trip.redecoded and (self._root / original).exists() else trip.file
        with self._open(polled) as db:
            counts, misses, events = db.event_counts(), db.misses(), db.last_events(trip.start)
        with self._open(trip.file) as db:
            return TripDiagnostics(counts, misses, events, db.sample_rates())

    def _paths(self) -> list[Path]:
        return sorted(self._root.glob(TRIP_FILES)) if self._root.is_dir() else []

    def _read_series(self, trip: TripDescription) -> TripSeries:
        with self._open(trip.file) as db:
            on_change = TripSeries.on_change_among(db.signals())
            samples = self._store.find(trip)
            return TripSeries(db.samples() if samples is None else samples, on_change)

    @contextlib.contextmanager
    def _open(self, file: str) -> Iterator[TripDatabase]:
        try:
            with TripDatabase(self._root / file) as db:
                yield db
        except sqlite3.Error as error:
            raise UnreadableTripError(str(error)) from error
