"""Writing of a trip: raw log and database."""

from __future__ import annotations

import re
import sqlite3
import threading
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from ...domain.signals.decoder import Decoder, Event, Sample
from ...domain.signals.definitions import RESPONSE_IDS, Definitions
from ...domain.signals.isotp import PassiveIsoTp

LINE = re.compile(r"^\((\d+\.\d+)\)\s+(\S+)\s+([0-9A-Fa-f]{3}|[0-9A-Fa-f]{8})#(R\d?|[0-9A-Fa-f]*)\s*$")


@dataclass(frozen=True)
class RawFrame:
    """One CAN frame of a raw log, in the format of `candump -l`, which `canplayer` reads back."""

    ts: float
    iface: str
    can_id: int
    ext: bool
    rtr: bool
    data: bytes

    @classmethod
    def of_line(cls, line: str) -> RawFrame | None:
        """The frame of a candump line; None for empty or unrecognised lines."""
        found = LINE.match(line)
        if found is None:
            return None
        ts, iface, ident, payload = found.groups()
        rtr = payload.upper().startswith("R")
        if not rtr and (len(payload) % 2 or len(payload) > 16):
            return None
        data = b"" if rtr else bytes.fromhex(payload)
        return cls(float(ts), iface, int(ident, 16), len(ident) == 8, rtr, data)

    def to_line(self) -> str:
        """The candump line, newline included."""
        ident = f"{self.can_id:08X}" if self.ext else f"{self.can_id:03X}"
        payload = "R" if self.rtr else self.data.hex().upper()
        return f"({self.ts:.6f}) {self.iface} {ident}#{payload}\n"


class RawLog:
    """Raw log written as frames arrive (candump format), shared by threads."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fh: TextIO = path.open("w", encoding="ascii")
        self._lock = threading.Lock()
        self.count = 0

    @staticmethod
    def read(path: Path) -> Iterator[RawFrame]:
        """Frames of a raw log; unreadable lines skipped."""
        with path.open(encoding="ascii", errors="replace") as file:
            for line in file:
                frame = RawFrame.of_line(line)
                if frame is not None:
                    yield frame

    def write(self, frame: RawFrame) -> None:
        """Appends one frame."""
        with self._lock:
            self._fh.write(frame.to_line())
            self.count += 1

    def flush(self) -> None:
        """Pushes what is buffered to the file."""
        with self._lock:
            self._fh.flush()

    def close(self) -> None:
        """Closes the file."""
        with self._lock:
            self._fh.close()


SCHEMA = """
CREATE TABLE session (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    started_utc TEXT NOT NULL,
    ended_utc TEXT,
    iface TEXT,
    mode TEXT,
    vin TEXT,
    defs_version TEXT NOT NULL,
    defs_sha256 TEXT NOT NULL,
    raw_file TEXT,
    tool_version TEXT
);
CREATE TABLE signal (name TEXT PRIMARY KEY, label TEXT, unit TEXT, source TEXT);
CREATE TABLE sample (ts REAL NOT NULL, signal TEXT NOT NULL, value REAL NOT NULL);
CREATE INDEX sample_signal_ts ON sample (signal, ts);
CREATE TABLE event (ts REAL NOT NULL, kind TEXT NOT NULL, detail TEXT);
"""


class SessionDb:
    """One SQLite database per session. Grouped writes, thread-safe."""

    def __init__(
        self,
        path: Path,
        defs: Definitions,
        *,
        iface: str,
        mode: str,
        raw_file: str | None,
        tool_version: str,
        started_utc: str | None = None,
        rollback_journal: bool = False,
    ) -> None:
        if path.exists():
            raise FileExistsError(path)
        self.path = path
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        # WAL: live reading by the dashboard. Classic journal when the reader is on a read-only mount, where SQLite
        # cannot create the WAL's -shm (live view served by the NAS).
        self._db.execute(f"PRAGMA journal_mode={'DELETE' if rollback_journal else 'WAL'}")
        self._db.executescript(SCHEMA)
        self._db.execute(
            "INSERT INTO session (id, started_utc, iface, mode, defs_version, defs_sha256, raw_file, tool_version)"
            " VALUES (1, ?, ?, ?, ?, ?, ?, ?)",
            (started_utc or self.utc_iso(), iface, mode, defs.version, defs.sha256, raw_file, tool_version),
        )
        self._db.executemany("INSERT INTO signal VALUES (?, ?, ?, ?)", self._signal_rows(defs))
        self._db.commit()
        self.samples = 0
        self.events = 0

    @staticmethod
    def utc_iso(ts: float | None = None) -> str:
        """ISO 8601 UTC time to the millisecond, of `ts` or now."""
        moment = datetime.now(UTC) if ts is None else datetime.fromtimestamp(ts, UTC)
        return moment.isoformat(timespec="milliseconds")

    def add(self, samples: Iterable[Sample], events: Iterable[Event]) -> None:
        """Adds samples and events (committed by `commit`)."""
        sample_rows = [(s.ts, s.signal, s.value) for s in samples]
        event_rows = [(e.ts, e.kind, e.detail) for e in events]
        if not sample_rows and not event_rows:
            return
        with self._lock:
            self._db.executemany("INSERT INTO sample VALUES (?, ?, ?)", sample_rows)
            self._db.executemany("INSERT INTO event VALUES (?, ?, ?)", event_rows)
            for e in events:
                if e.kind == "vin":
                    self._db.execute("UPDATE session SET vin = ? WHERE id = 1", (e.detail,))
            self.samples += len(sample_rows)
            self.events += len(event_rows)

    def commit(self) -> None:
        """Writes what was added since the last commit."""
        with self._lock:
            self._db.commit()

    def suspend(self) -> None:
        """Closes without marking the end: the session can resume, or stay "interrupted"."""
        with self._lock:
            self._db.commit()
            self._db.close()

    def close(self, ended_utc: str | None = None) -> None:
        """Marks the end of the session and folds the WAL into the database."""
        with self._lock:
            self._db.execute("UPDATE session SET ended_utc = ? WHERE id = 1", (ended_utc or self.utc_iso(),))
            self._db.commit()
            self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            self._db.close()

    @staticmethod
    def _signal_rows(defs: Definitions) -> list[tuple[str, str, str, str]]:
        rows = [
            (s.name, s.label, s.unit, f"{s.service:02X}:{s.ident:0{2 if s.service == 0x01 else 4}X}")
            for s in defs.signals
        ]
        rows += [(d.name, d.label, d.unit, f"derived:{d.formula.text}") for d in defs.derived]
        rows += [(b.name, b.label, b.unit, f"can:{b.can_id:03X}:{b.formula.text}") for b in defs.broadcast]
        return rows


class FrameRecorder:
    """Frames of a recording: raw log, broadcast decoding, counters."""

    def __init__(self, defs: Definitions, raw: RawLog | None, db: SessionDb, iface: str) -> None:
        self.raw = raw
        self.db = db
        self.iface = iface
        self.decoder = Decoder(defs)
        self.isotp = PassiveIsoTp(RESPONSE_IDS)
        self.frames = 0
        self.error_frames = 0

    def handle(self, frame: RawFrame) -> None:
        """Logs one received frame and stores what it decodes into."""
        self.frames += 1
        if self.raw is not None:
            self.raw.write(frame)
        if frame.ext or frame.rtr:
            return
        payload = self.isotp.feed(frame.can_id, frame.data)
        if payload is not None:
            self.db.add(*self.decoder.decode(frame.ts, payload))
        self.db.add(*self.decoder.decode_broadcast(frame.ts, frame.can_id, frame.data))

    def add_events(self, events: Iterable[Event]) -> None:
        """Stores events that do not come from a frame."""
        self.db.add((), events)

    def print_counts(self) -> None:
        """Prints the counters at the end of a recording."""
        print(f"frames: {self.frames}  samples: {self.db.samples}  events: {self.db.events}")
        if self.error_frames:
            print(f"error frames: {self.error_frames}")
