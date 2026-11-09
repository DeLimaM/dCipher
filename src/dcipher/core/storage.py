"""Stockage d'une session : couche brute (candump) + couche décodée (SQLite)."""

from __future__ import annotations

import re
import sqlite3
import threading
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from .decoder import Event, Sample
from .definitions import Definitions


@dataclass(frozen=True)
class RawFrame:
    ts: float
    iface: str
    can_id: int
    ext: bool
    rtr: bool
    data: bytes


# ---------------------------------------------------------------- brute ----

_LINE = re.compile(r"^\((\d+\.\d+)\)\s+(\S+)\s+([0-9A-Fa-f]{3}|[0-9A-Fa-f]{8})#(R\d?|[0-9A-Fa-f]*)\s*$")


def format_raw(frame: RawFrame) -> str:
    """Format `candump -l`, relu par `canplayer`."""
    ident = f"{frame.can_id:08X}" if frame.ext else f"{frame.can_id:03X}"
    payload = "R" if frame.rtr else frame.data.hex().upper()
    return f"({frame.ts:.6f}) {frame.iface} {ident}#{payload}\n"


def parse_raw(line: str) -> RawFrame | None:
    """Ligne candump → trame ; None pour les lignes vides ou non reconnues."""
    m = _LINE.match(line)
    if m is None:
        return None
    ts, iface, ident, payload = m.groups()
    rtr = payload.upper().startswith("R")
    if not rtr and (len(payload) % 2 or len(payload) > 16):
        return None
    data = b"" if rtr else bytes.fromhex(payload)
    return RawFrame(float(ts), iface, int(ident, 16), len(ident) == 8, rtr, data)


def read_raw(path: Path) -> Iterator[RawFrame]:
    with path.open(encoding="ascii", errors="replace") as fh:
        for line in fh:
            frame = parse_raw(line)
            if frame is not None:
                yield frame


class RawLog:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._fh: TextIO = path.open("w", encoding="ascii")
        self._lock = threading.Lock()
        self.count = 0

    def write(self, frame: RawFrame) -> None:
        with self._lock:
            self._fh.write(format_raw(frame))
            self.count += 1

    def flush(self) -> None:
        with self._lock:
            self._fh.flush()

    def close(self) -> None:
        with self._lock:
            self._fh.close()


# -------------------------------------------------------------- décodée ----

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


def utc_iso(ts: float | None = None) -> str:
    moment = datetime.now(UTC) if ts is None else datetime.fromtimestamp(ts, UTC)
    return moment.isoformat(timespec="milliseconds")


class SessionDb:
    """Une base SQLite par session. Écritures groupées, sûres entre threads."""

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
        # WAL : lecture en direct par le tableau de bord. Journal classique quand le lecteur est sur un montage en
        # lecture seule, où SQLite ne peut pas créer le -shm du WAL (direct servi par le NAS).
        self._db.execute(f"PRAGMA journal_mode={'DELETE' if rollback_journal else 'WAL'}")
        self._db.executescript(SCHEMA)
        self._db.execute(
            "INSERT INTO session (id, started_utc, iface, mode, defs_version, defs_sha256, raw_file, tool_version)"
            " VALUES (1, ?, ?, ?, ?, ?, ?, ?)",
            (started_utc or utc_iso(), iface, mode, defs.version, defs.sha256, raw_file, tool_version),
        )
        rows = [
            (s.name, s.label, s.unit, f"{s.service:02X}:{s.ident:0{2 if s.service == 0x01 else 4}X}")
            for s in defs.signals
        ]
        rows += [(d.name, d.label, d.unit, f"derived:{d.formula.text}") for d in defs.derived]
        rows += [(b.name, b.label, b.unit, f"can:{b.can_id:03X}:{b.formula.text}") for b in defs.broadcast]
        self._db.executemany("INSERT INTO signal VALUES (?, ?, ?, ?)", rows)
        self._db.commit()
        self.samples = 0
        self.events = 0

    def add(self, samples: Iterable[Sample], events: Iterable[Event]) -> None:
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
        with self._lock:
            self._db.commit()

    def suspend(self) -> None:
        """Ferme sans marquer la fin : la session pourra reprendre, ou rester « interrompue »."""
        with self._lock:
            self._db.commit()
            self._db.close()

    def close(self, ended_utc: str | None = None) -> None:
        with self._lock:
            self._db.execute("UPDATE session SET ended_utc = ? WHERE id = 1", (ended_utc or utc_iso(),))
            self._db.commit()
            self._db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            self._db.close()
