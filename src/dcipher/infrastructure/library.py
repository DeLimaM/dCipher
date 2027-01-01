"""The trips of a folder."""

import filecmp
import hashlib
import json
import logging
import os
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from ..application.trips import MadeTrip, Recording, RenderedAnswer
from ..domain.analysis.totals import TripTotals
from ..domain.cutting import TripSpan
from ..domain.dating import TripOrigin
from ..domain.decoding import DatedRecord, DecodedTrip
from ..domain.trips import TripDescription, TripList
from .candump import LogReader
from .files import write_atomically
from .tripfile import TripFile, TripHead, write_trip_file
from .tripformat import TripReader, TripWriter

log = logging.getLogger("ingest")

BOARD, LAPTOP, MADE = ".bin", ".log", ".trip"
ID_FORMAT = "%Y%m%dT%H%M%SZ"
OVERVIEW = "all-trips.gz"


class TripFolder:
    """For each trip, its recording (`.bin` from the board, `.log` from the laptop) and the file made of it (`.trip`).

    `version` identifies the code and the definitions in use: a file they did not make is not current.
    """

    def __init__(self, root: Path, version: str) -> None:
        self.root = root
        self.version = version
        self._heads: dict[Path, tuple[tuple[int, int], TripHead | None]] = {}

    def holds(self, trip_id: str) -> bool:
        """Whether this identifier is used."""
        return any(self._path(trip_id, suffix).exists() for suffix in (BOARD, LAPTOP, MADE))

    def keep_recording(self, trip_id: str, span: TripSpan) -> Recording | None:
        """Keeps the recording of a trip cut from the archive. None if a current file is already made of the same."""
        path = self._path(trip_id, BOARD)
        temporary = path.with_name(f".{path.name}.tmp")
        with temporary.open("wb") as out:
            writer = TripWriter(out, span.header)
            for record in span.records():
                writer.add(record)
            out.flush()
            os.fsync(out.fileno())
        if self._is_made_of(path, span.origin) and filecmp.cmp(temporary, path, shallow=False):
            temporary.unlink()
            return None
        temporary.replace(path)
        return Recording(span.origin, _dated(path, span.origin.start))

    def _is_made_of(self, recording: Path, origin: TripOrigin) -> bool:
        """Whether a current file was made since this recording is there, with the same date."""
        made = self._path(recording.stem, MADE)
        head = self._head(made)
        if head is None or (head.version, head.origin) != (self.version, origin) or not recording.exists():
            return False
        return made.stat().st_mtime_ns >= recording.stat().st_mtime_ns

    def remove(self, trip_id: str) -> None:
        """Removes a trip of the archive, its recording included."""
        for suffix in (MADE, BOARD):
            self._path(trip_id, suffix).unlink(missing_ok=True)

    def recording(self, trip_id: str) -> Recording:
        """The recording of a trip, dated as in its file; without a date in the file, to the second, from its name."""
        path, text = self._path(trip_id, BOARD), self._path(trip_id, LAPTOP)
        if not path.exists():
            reader = LogReader(text)
            return Recording(TripOrigin(reader.start, source="laptop"), reader)
        head = self._head(self._path(trip_id, MADE))
        named = datetime.strptime(trip_id, ID_FORMAT).replace(tzinfo=UTC).timestamp()
        origin = TripOrigin(named, approximate=True) if head is None else head.origin
        return Recording(origin, _dated(path, origin.start))

    def to_make(self) -> list[str]:
        """The trips whose file is missing or not current, newest first."""
        recorded = {path.stem for suffix in (BOARD, LAPTOP) for path in self.root.glob(f"[!.]*{suffix}")}
        heads = {trip_id: self._head(self._path(trip_id, MADE)) for trip_id in recorded}
        stale = (trip_id for trip_id, head in heads.items() if head is None or head.version != self.version)
        return sorted(stale, reverse=True)

    def save(self, trip: MadeTrip) -> None:
        """Keeps the file of a trip."""
        write_trip_file(self._path(trip.description.id, MADE), self.version, trip)

    def all(self) -> TripList:
        """The trips that have a file."""
        heads = (self._head(path) for path in self.root.glob(f"[!.]*{MADE}"))
        return TripList(head.description for head in heads if head is not None)

    def content(self, trip_id: str) -> DecodedTrip:
        """The samples and the events of a trip."""
        return TripFile(self._path(trip_id, MADE)).content()

    def totals(self, trip: TripDescription) -> TripTotals | None:
        """What a trip adds to the All trips page, None if its file is not current."""
        file = self._current_file(trip)
        return None if file is None else file.totals()

    def answer(self, trip: TripDescription, kind: str) -> RenderedAnswer | None:
        """The answer of this kind about a trip, None if its file is not current."""
        file = self._current_file(trip)
        return None if file is None else file.answer(kind)

    def overview(self, trips: TripList) -> RenderedAnswer | None:
        """The All trips page, None if it was not kept for exactly these trips."""
        kept, answer = self._kept_overview()
        return answer if kept.get("key") == self._overview_key(trips) else None

    def overview_of_another_version(self) -> RenderedAnswer | None:
        """The All trips page that other code or definitions made, None once the present ones have made theirs."""
        kept, answer = self._kept_overview()
        return None if kept.get("version") == self.version else answer

    def save_overview(self, trips: TripList, answer: RenderedAnswer) -> None:
        """Keeps the All trips page of these trips."""
        head = json.dumps({"version": self.version, "key": self._overview_key(trips), "etag": answer.etag})
        write_atomically(self.root / OVERVIEW, head.encode() + b"\n" + answer.compressed)

    def _kept_overview(self) -> tuple[dict[str, str], RenderedAnswer | None]:
        """What the All trips page was made from, and the page; nothing without one."""
        try:
            head, _, compressed = (self.root / OVERVIEW).read_bytes().partition(b"\n")
        except FileNotFoundError:
            return {}, None
        kept = json.loads(head)
        return kept, RenderedAnswer(kept["etag"], compressed)

    def _overview_key(self, trips: TripList) -> str:
        return hashlib.sha256("".join([self.version, *(trip.revision for trip in trips)]).encode()).hexdigest()

    def _path(self, trip_id: str, suffix: str) -> Path:
        return self.root / f"{trip_id}{suffix}"

    def _current_file(self, trip: TripDescription) -> TripFile | None:
        path = self._path(trip.id, MADE)
        head = self._head(path)
        current = head is not None and (head.version, head.description.revision) == (self.version, trip.revision)
        return TripFile(path) if current else None

    def _head(self, path: Path) -> TripHead | None:
        """The head of a trip file, read again when the file changes; None if it is missing or unreadable."""
        try:
            stat = path.stat()
        except FileNotFoundError:
            return None
        stamp = (stat.st_mtime_ns, stat.st_size)
        known = self._heads.get(path)
        if known is None or known[0] != stamp:
            known = self._heads[path] = (stamp, _read_head(path))
        return known[1]


def _read_head(path: Path) -> TripHead | None:
    try:
        return TripFile(path).head()
    except (sqlite3.Error, ValueError, TypeError, KeyError) as error:  # damaged, or written by another version
        log.warning("trip file %s unreadable: %s", path.name, error)
        return None


def _dated(path: Path, start: float) -> Iterator[DatedRecord]:
    """The records with their time, to the microsecond like the text form: the same trip gives the same samples."""
    for record in TripReader(path):
        yield round(start + record.ms / 1000, 6), record
