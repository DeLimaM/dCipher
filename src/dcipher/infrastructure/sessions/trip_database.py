"""One trip database (SQLite), read without ever writing to it nor next to it."""

from __future__ import annotations

import os
import sqlite3
from array import array
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple
from urllib.parse import quote

from ...domain.analysis.fuel import CounterFlow, counter_series
from ...domain.analysis.series import Samples, empty_curve
from ...domain.analysis.statistics import HOLD_CAP_SECONDS
from ...domain.trips import LoggedEvent, RecordedSignal, SignalRate


class SessionHeader(NamedTuple):
    """The `session` row of a trip database; no end: still being recorded, or cut off."""

    started_utc: str
    ended_utc: str | None
    iface: str | None
    mode: str | None
    vin: str | None
    defs_version: str


MAX_EVENTS = 300  # listed in Diagnostics, the latest first


class TripDatabase:
    """Read access to a trip file, to use in a `with` block.

    A WAL database is read as immutable (no -wal nor -shm created next to it) when nothing can be pending in its WAL:
    folder not writable (NAS read-only mount, where SQLite could not create the -shm anyway), or no non-empty -wal
    file (finished trip). A trip being recorded, or a database with a classic journal (a trip the NAS is receiving),
    reads normally: locks work there. Sorting stays in memory: the NAS reception service has no writable /tmp.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        frozen = self._uses_wal() and (not os.access(path.parent, os.W_OK) or not self._wal_in_use())
        uri = f"file:{quote(str(path))}?mode=ro{'&immutable=1' if frozen else ''}"
        self._db = sqlite3.connect(uri, uri=True, timeout=2.0, check_same_thread=False)
        self._db.execute("PRAGMA temp_store = MEMORY")

    def __enter__(self) -> TripDatabase:
        return self

    def __exit__(self, *_: object) -> None:
        self._db.close()

    def header(self) -> SessionHeader | None:
        """What the recorder wrote about the trip, None for an empty database."""
        row = self._db.execute(f"SELECT {', '.join(SessionHeader._fields)} FROM session").fetchone()
        return None if row is None else SessionHeader(*row)

    def extent(self) -> tuple[int, float | None, float | None]:
        """Number of samples, time of the first and of the last."""
        count, first, last = self._db.execute("SELECT COUNT(*), MIN(ts), MAX(ts) FROM sample").fetchone()
        return count, first, last

    def event_count(self) -> int:
        """Number of events."""
        count: int = self._db.execute("SELECT COUNT(*) FROM event").fetchone()[0]
        return count

    def integral(self, signal: str) -> tuple[float | None, float | None]:
        """Time integral (value × hours, each value held 30 s at most) and maximum of a signal."""
        total, top = self._db.execute(
            "SELECT SUM(v * dt) / 3600, MAX(v) FROM (SELECT value AS v, "
            "MIN(LEAD(ts) OVER (ORDER BY ts) - ts, ?) AS dt FROM sample WHERE signal = ?)",
            (HOLD_CAP_SECONDS, signal),
        ).fetchone()
        return total, top

    def values(self, signal: str) -> Iterator[float]:
        """The values of a signal, in order."""
        for (value,) in self._db.execute("SELECT value FROM sample WHERE signal = ? ORDER BY ts", (signal,)):
            yield value

    def distinct_values(self, signals: list[str]) -> Iterator[tuple[str, float]]:
        """Each value taken by each of `signals`."""
        marks = ",".join("?" * len(signals))
        yield from self._db.execute(f"SELECT DISTINCT signal, value FROM sample WHERE signal IN ({marks})", signals)

    def signals(self) -> list[RecordedSignal]:
        """The signals of the trip, as recorded."""
        return [RecordedSignal(*row) for row in self._db.execute("SELECT name, label, unit, source FROM signal")]

    def signal_of_source(self, source: str) -> str | None:
        """Name of the signal read from `source`."""
        row = self._db.execute("SELECT name FROM signal WHERE source = ?", (source,)).fetchone()
        return row[0] if row else None

    def has_sample_before(self, signal: str, ts: float) -> bool:
        """Whether the signal has a sample before `ts`."""
        query = "SELECT 1 FROM sample WHERE signal = ? AND ts < ? LIMIT 1"
        return self._db.execute(query, (signal, ts)).fetchone() is not None

    def samples(self) -> Samples:
        """Every sample by signal, and the series computed from the fuel counter."""
        curves: dict[str, tuple[array[float], array[float]]] = {}
        flow_rows: list[tuple[float, str, float]] = []
        for name, ts, value in self._db.execute("SELECT signal, ts, value FROM sample ORDER BY ts"):
            entry = curves.get(name)
            if entry is None:
                entry = curves[name] = empty_curve()
            entry[0].append(ts)
            entry[1].append(value)
            if name in CounterFlow.INPUTS:
                flow_rows.append((ts, name, value))
        return {**curves, **counter_series(flow_rows)}

    def events_of(self, kinds: tuple[str, ...]) -> list[tuple[float, str, str | None]]:
        """Time, kind and detail of the events of these kinds, in order."""
        marks = ",".join("?" * len(kinds))
        query = f"SELECT ts, kind, detail FROM event WHERE kind IN ({marks}) ORDER BY ts"
        return self._db.execute(query, kinds).fetchall()

    def event_counts(self) -> dict[str, int]:
        """Number of events of each kind."""
        return dict(self._db.execute("SELECT kind, COUNT(*) FROM event GROUP BY kind").fetchall())

    def misses(self) -> dict[str, int]:
        """Unanswered requests, per signal."""
        query = "SELECT detail, COUNT(*) FROM event WHERE kind = 'miss' GROUP BY detail"
        return dict(self._db.execute(query).fetchall())

    def last_events(self, t0: float) -> list[LoggedEvent]:
        """The latest events, times in seconds since `t0`."""
        query = "SELECT ts, kind, detail FROM event ORDER BY ts DESC LIMIT ?"
        rows = self._db.execute(query, (MAX_EVENTS,))
        return [LoggedEvent(round(ts - t0, 1), kind, detail) for ts, kind, detail in rows]

    def sample_rates(self) -> list[SignalRate]:
        """How often each signal was recorded, by name."""
        query = "SELECT signal, COUNT(*), MIN(ts), MAX(ts) FROM sample GROUP BY signal"
        return [
            SignalRate(name, count, count / (last - first) if last > first else None)
            for name, count, first, last in sorted(self._db.execute(query).fetchall())
        ]

    def _uses_wal(self) -> bool:
        """Byte 18 of the SQLite header: 2 for WAL, 1 for the classic journal."""
        try:
            with self.path.open("rb") as file:
                file.seek(18)
                return file.read(1) != b"\x01"
        except OSError:
            return True

    def _wal_in_use(self) -> bool:
        """A non-empty -wal file: a writer has, or may have, data not yet in the database file."""
        try:
            return self.path.with_name(self.path.name + "-wal").stat().st_size > 0
        except OSError:
            return False
