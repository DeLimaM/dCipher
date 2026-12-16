"""One trip database (SQLite), read without ever writing to it nor next to it."""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..domain.trip.trip_event import POLL_PAUSED, POLL_RESUMED, POLL_SENT_AGAIN, POLL_UNSENT, SIGNAL_DROPPED
from .fuelcounter import CounterFlow, CounterRate
from .measures import COUNTER_ML_PER_COUNT, VALID_RAW, Series
from .timeseries import HOLD_CAP_SECONDS

TRIP_MIN_KM = 0.2  # below that: stationary test or manoeuvre, not a trip
UNSENT_MIN_S = 5.0  # a shorter run of requests the board could not send costs a few samples: not reported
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

    def _uses_wal(self) -> bool:
        """Byte 18 of the SQLite header: 2 for WAL, 1 for the classic journal."""
        try:
            with self.path.open("rb") as fh:
                fh.seek(18)
                return fh.read(1) != b"\x01"
        except OSError:
            return True

    def _wal_in_use(self) -> bool:
        """A non-empty -wal file: a writer has, or may have, data not yet in the database file."""
        try:
            return self.path.with_name(self.path.name + "-wal").stat().st_size > 0
        except OSError:
            return False

    # --------------------------------------------------------------- description ----

    def session(self) -> dict[str, Any] | None:
        """What the recorder wrote about the trip, None for an empty database."""
        columns = ("started_utc", "ended_utc", "iface", "mode", "vin", "defs_version")
        row = self._db.execute(f"SELECT {', '.join(columns)} FROM session").fetchone()
        return None if row is None else dict(zip(columns, row, strict=True))

    def extent(self) -> tuple[int, float | None, float | None]:
        """Number of samples, time of the first and of the last."""
        count, first, last = self._db.execute("SELECT COUNT(*), MIN(ts), MAX(ts) FROM sample").fetchone()
        return count, first, last

    def event_count(self) -> int:
        """Number of events."""
        count: int = self._db.execute("SELECT COUNT(*) FROM event").fetchone()[0]
        return count

    def _integral(self, signal: str) -> tuple[float | None, float | None]:
        """Time integral (value × hours, each value held 30 s at most) and maximum of a signal."""
        total, top = self._db.execute(
            "SELECT SUM(v * dt) / 3600, MAX(v) FROM (SELECT value AS v, "
            "MIN(LEAD(ts) OVER (ORDER BY ts) - ts, ?) AS dt FROM sample WHERE signal = ?)",
            (HOLD_CAP_SECONDS, signal),
        ).fetchone()
        return total, top

    def summary(self) -> dict[str, Any]:
        """What is needed to recognise a trip in a long list, without loading its measures."""
        distance, top_speed = self._integral("speed_can")
        # The 66A counter first, as in the trip's statistics; the injected quantity for trips without it.
        counter = self._db.execute("SELECT value FROM sample WHERE signal = 'fuel_counter' ORDER BY ts")
        counts = CounterRate.total([value for (value,) in counter])
        fuel = counts * COUNTER_ML_PER_COUNT / 1000 if counts else self._integral("fuel_inj_lh")[0]
        distance = distance or 0.0
        modes = {row[0] for row in self._db.execute("SELECT DISTINCT value FROM sample WHERE signal = 'eco_mode'")}
        first = self._db.execute(  # 0x5DA sends 0xFF (215 °C) at key-on: the first real reading
            "SELECT value FROM sample WHERE signal = 'coolant_can' AND value != 215 ORDER BY ts LIMIT 1"
        ).fetchone()
        return {
            "distance_km": distance,
            "top_speed": top_speed,
            "l100": 100 * fuel / distance if fuel and distance >= TRIP_MIN_KM else None,
            "eco": {frozenset({1.0}): "eco", frozenset({2.0}): "normal"}.get(
                frozenset(modes), "mixed" if modes else None
            ),
            "coolant_start": first[0] if first else None,
        }

    def changing(self, names: list[str]) -> list[str]:
        """Those of `names` that take at least two valid values: the car fills the field."""
        if not names:
            return []
        values: dict[str, set[float]] = {}
        marks = ",".join("?" * len(names))
        query = f"SELECT DISTINCT signal, value FROM sample WHERE signal IN ({marks})"
        for name, value in self._db.execute(query, names):
            if name not in VALID_RAW or value in VALID_RAW[name]:
                values.setdefault(name, set()).add(value)
        return sorted(name for name, found in values.items() if len(found) >= 2)

    # ------------------------------------------------------------------- polling ----

    def _polled_signal(self, detail: str) -> str | None:
        """Name of the polled signal a polling event is about. The board writes the request (service, then identifier
        on two bytes, in hex), the laptop's poller the signal's name."""
        row = self._db.execute("SELECT name FROM signal WHERE name = ?", (detail,)).fetchone()
        if row is None and len(detail) >= 6:
            service, ident = detail[:2].upper(), detail[2:6].upper()
            source = f"{service}:{ident[2:] if service == '01' else ident}"  # as SessionDb writes it
            row = self._db.execute("SELECT name FROM signal WHERE source = ?", (source,)).fetchone()
        return row[0] if row else None

    def _answered_before(self, signal: str | None, ts: float) -> bool:
        query = "SELECT 1 FROM sample WHERE signal = ? AND ts < ? LIMIT 1"
        return signal is not None and self._db.execute(query, (signal, ts)).fetchone() is not None

    def silenced(self, t0: float) -> list[dict[str, Any]]:
        """The polling that worked in this trip, then went silent, one entry per episode, `from` and `to` in seconds
        since `t0` (`to` None: until the end of the trip):
        - `paused`: a request that had answered, paused by the board until it answers again;
        - `dropped`: a request removed for the rest of the trip after it had answered. One removed without ever
          answering is a PID the engine computer does not support: left out;
        - `unsent`: the board's CAN driver refused every request for UNSENT_MIN_S or more (no `request`, no `signal`).
        """
        found: list[dict[str, Any]] = []
        paused: dict[str, dict[str, Any]] = {}
        unsent: dict[str, Any] | None = None
        rows = self._db.execute(
            "SELECT ts, kind, detail FROM event WHERE kind IN (?, ?, ?, ?, ?) ORDER BY ts",
            (SIGNAL_DROPPED, POLL_PAUSED, POLL_RESUMED, POLL_UNSENT, POLL_SENT_AGAIN),
        ).fetchall()
        for ts, kind, detail in rows:
            at = round(ts - t0, 1)
            request = (detail or "")[:6] if kind != SIGNAL_DROPPED else detail or ""
            if kind == POLL_RESUMED:
                if request in paused:
                    paused.pop(request)["to"] = at
                continue
            if kind == POLL_UNSENT:
                unsent = {"kind": "unsent", "request": None, "signal": None, "from": at, "to": None}
                found.append(unsent)
                continue
            if kind == POLL_SENT_AGAIN:
                if unsent is not None:
                    unsent["to"] = at
                    unsent = None
                continue
            signal = self._polled_signal(request)
            if kind == SIGNAL_DROPPED and not self._answered_before(signal, ts):
                continue
            entry = {"kind": kind.split("_")[1], "request": request, "signal": signal, "from": at, "to": None}
            found.append(entry)
            if kind == POLL_PAUSED:
                paused[request] = entry
        return [e for e in found if e["kind"] != "unsent" or e["to"] is None or e["to"] - e["from"] >= UNSENT_MIN_S]

    # ------------------------------------------------------------------- content ----

    def signals(self) -> Iterator[tuple[str, str | None, str | None, str | None]]:
        """Name, label, unit and source of each signal, as recorded."""
        yield from self._db.execute("SELECT name, label, unit, source FROM signal")

    def series(self) -> Series:
        """Every sample by signal, and the series computed from the fuel counter."""
        series: Series = {}
        flow_rows: list[tuple[float, str, float]] = []
        for name, ts, value in self._db.execute("SELECT signal, ts, value FROM sample ORDER BY ts"):
            entry = series.get(name)
            if entry is None:
                entry = series[name] = ([], [])
            entry[0].append(ts)
            entry[1].append(value)
            if name in CounterFlow.INPUTS:
                flow_rows.append((ts, name, value))
        series.update(CounterFlow.over(flow_rows))
        return series

    def event_counts(self) -> dict[str, int]:
        """Number of events of each kind."""
        return dict(self._db.execute("SELECT kind, COUNT(*) FROM event GROUP BY kind").fetchall())

    def misses(self) -> dict[str, int]:
        """Unanswered requests, per signal."""
        query = "SELECT detail, COUNT(*) FROM event WHERE kind = 'miss' GROUP BY detail"
        return dict(self._db.execute(query).fetchall())

    def last_events(self, t0: float) -> list[dict[str, Any]]:
        """The latest events, times in seconds since `t0`."""
        query = "SELECT ts, kind, detail FROM event ORDER BY ts DESC LIMIT ?"
        rows = self._db.execute(query, (MAX_EVENTS,)).fetchall()
        return [{"t": round(ts - t0, 1), "kind": kind, "detail": detail} for ts, kind, detail in rows]

    def sample_rates(self) -> list[tuple[str, int, float | None]]:
        """Per signal: name, number of samples, samples per second."""
        query = "SELECT signal, COUNT(*), MIN(ts), MAX(ts) FROM sample GROUP BY signal"
        return [
            (name, count, count / (last - first) if last > first else None)
            for name, count, first, last in sorted(self._db.execute(query).fetchall())
        ]
