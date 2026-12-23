"""The trips of a folder."""

import contextlib
import sqlite3
import threading
from collections import OrderedDict
from collections.abc import Iterator
from pathlib import Path

from ...application.answers import UnreadableTripError
from ...domain.analysis.series import TripSeries, broadcast_among
from ...domain.trips import RecordedSignal, TripDescription, TripDiagnostics, TripList
from ..tripcache import SeriesStore
from .describing import TripDescriber
from .trip_database import TripDatabase

MAX_CACHED_SERIES = 4  # trips kept in memory for the statistics of a span
MAX_CACHED_SAMPLES = 2_500_000  # 40 MB: the NAS has little memory to spare; the trip being read always stays


class SeriesCache:
    """Samples in memory by trip version, the least recently read removed first."""

    def __init__(self) -> None:
        self._series: OrderedDict[tuple[str, str], TripSeries] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, version: tuple[str, str]) -> TripSeries | None:
        """The samples of this version of a trip, if they are in memory."""
        with self._lock:
            found = self._series.get(version)
            if found is not None:
                self._series.move_to_end(version)
            return found

    def put(self, version: tuple[str, str], series: TripSeries) -> None:
        """Keeps the samples, in place of the oldest ones if there is too much."""
        with self._lock:
            self._series[version] = series
            while len(self._series) > 1 and self._is_full():
                self._series.popitem(last=False)

    def clear(self) -> None:
        """Frees the memory."""
        with self._lock:
            self._series.clear()

    def _is_full(self) -> bool:
        return len(self._series) > MAX_CACHED_SERIES or sum(map(len, self._series.values())) > MAX_CACHED_SAMPLES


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
            on_change = broadcast_among(db.signals())
            samples = self._store.find(trip)
            return TripSeries(db.samples() if samples is None else samples, on_change)

    @contextlib.contextmanager
    def _open(self, file: str) -> Iterator[TripDatabase]:
        try:
            with TripDatabase(self._root / file) as db:
                yield db
        except sqlite3.Error as error:
            raise UnreadableTripError(str(error)) from error
