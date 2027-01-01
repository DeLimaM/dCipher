"""The file of a trip: what the dashboard shows of it, in one SQLite database."""

from __future__ import annotations

import json
import sqlite3
import zlib
from array import array
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, NamedTuple
from urllib.parse import quote

from ..application.trips import MadeTrip, RenderedAnswer
from ..domain.analysis.measure_catalog import MEASURE_BY_ID
from ..domain.analysis.series import Samples
from ..domain.analysis.span import TripIndicators
from ..domain.analysis.statistics import ValueBins, bin_step
from ..domain.analysis.totals import MeasureMoments, TripTotals
from ..domain.dating import TripOrigin
from ..domain.decoding import DecodedTrip
from ..domain.signals.decoder import Event
from ..domain.trips import RecordedSignal, Silence, TripDescription

SCHEMA = """
CREATE TABLE trip (version TEXT NOT NULL, origin TEXT NOT NULL, description TEXT NOT NULL, totals BLOB);
CREATE TABLE signal (
    name TEXT PRIMARY KEY, label TEXT NOT NULL, unit TEXT NOT NULL, source TEXT NOT NULL,
    times BLOB NOT NULL, vals BLOB NOT NULL
);
CREATE TABLE event (ts REAL NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TABLE answer (kind TEXT PRIMARY KEY, etag TEXT NOT NULL, compressed BLOB NOT NULL);
"""
FAST = 1  # zlib level: a higher one saves little here and takes several times longer


def write_trip_file(path: Path, version: str, trip: MadeTrip) -> None:
    """Writes the whole file, then puts it in place of the previous one."""
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.unlink(missing_ok=True)
    totals = None if trip.totals is None else zlib.compress(json.dumps(_stored_totals(trip.totals)).encode())
    with closing(sqlite3.connect(temporary)) as db, db:
        db.executescript(SCHEMA)
        db.execute(
            "INSERT INTO trip VALUES (?, ?, ?, ?)",
            (version, json.dumps(trip.decoded.origin), json.dumps(trip.description.to_json()), totals),
        )
        db.executemany("INSERT INTO signal VALUES (?, ?, ?, ?, ?, ?)", _signal_rows(trip.decoded))
        db.executemany("INSERT INTO event VALUES (?, ?, ?)", ((e.ts, e.kind, e.detail) for e in trip.decoded.events))
        db.executemany(
            "INSERT INTO answer VALUES (?, ?, ?)", ((kind, *answer) for kind, answer in trip.answers.items())
        )
    temporary.replace(path)


def _signal_rows(trip: DecodedTrip) -> Iterator[tuple[str, str, str, str, bytes, bytes]]:
    for signal in trip.signals:
        times, values = trip.samples.get(signal.name, ((), ()))
        yield *signal, _packed(times), _packed(values)


def _packed(numbers: Sequence[float]) -> bytes:
    return zlib.compress(array("d", numbers).tobytes(), FAST)


def _unpacked(packed: bytes) -> array[float]:
    numbers = array("d")
    numbers.frombytes(zlib.decompress(packed))
    return numbers


def _stored_totals(totals: TripTotals) -> dict[str, object]:
    return {
        **vars(totals),
        "kpis": vars(totals.kpis),
        "heat": [[column, row, seconds] for (column, row), seconds in totals.heat.items()],
        "measures": {
            ident: {**vars(moments), "bins": list(moments.bins.cells.items())}
            for ident, moments in totals.measures.items()
        },
    }


def _totals(stored: dict[str, Any]) -> TripTotals:
    measures = {
        ident: MeasureMoments(**{**moments, "bins": ValueBins(bin_step(MEASURE_BY_ID[ident]), dict(moments["bins"]))})
        for ident, moments in stored["measures"].items()
    }
    heat = {(column, row): seconds for column, row, seconds in stored["heat"]}
    return TripTotals(**{**stored, "kpis": TripIndicators(**stored["kpis"]), "heat": heat, "measures": measures})


def _description(stored: dict[str, Any]) -> TripDescription:
    silenced = [Silence(s["kind"], s["request"], s["signal"], s["from"], s["to"]) for s in stored["silenced"]]
    return TripDescription(**{**stored, "silenced": silenced})


class TripHead(NamedTuple):
    """The content of a trip file without its samples: what made it, how the trip is dated, its line in the list."""

    version: str
    origin: TripOrigin
    description: TripDescription


class TripFile:
    """Read access to the file of a trip, which is never changed in place."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def head(self) -> TripHead:
        """The content of the file without its samples."""
        version, origin, description = self._row("SELECT version, origin, description FROM trip")
        return TripHead(version, TripOrigin(*json.loads(origin)), _description(json.loads(description)))

    def totals(self) -> TripTotals | None:
        """What the trip adds to the All trips page."""
        (packed,) = self._row("SELECT totals FROM trip")
        return None if packed is None else _totals(json.loads(zlib.decompress(packed)))

    def answer(self, kind: str) -> RenderedAnswer:
        """The answer of the dashboard of this kind."""
        return RenderedAnswer(*self._row("SELECT etag, compressed FROM answer WHERE kind = ?", kind))

    def content(self) -> DecodedTrip:
        """The samples and the events."""
        origin = self.head().origin
        with self._open() as db:
            rows = db.execute("SELECT name, label, unit, source, times, vals FROM signal ORDER BY rowid").fetchall()
            events = [Event(*row) for row in db.execute("SELECT ts, kind, detail FROM event ORDER BY rowid")]
        samples: Samples = {row[0]: (times, _unpacked(row[5])) for row in rows if (times := _unpacked(row[4]))}
        return DecodedTrip(origin, [RecordedSignal(*row[:4]) for row in rows], samples, events)

    def _row(self, query: str, *values: str) -> tuple[Any, ...]:
        with self._open() as db:
            found: tuple[Any, ...] | None = db.execute(query, values).fetchone()
        if found is None:
            raise sqlite3.DatabaseError(f"nothing for: {query}")
        return found

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        # Immutable: no lock and no file next to it, which a read-only mount refuses.
        with closing(sqlite3.connect(f"file:{quote(str(self._path))}?immutable=1", uri=True)) as db:
            yield db
