"""What was computed about the trips, kept on disk next to them."""

import contextlib
import errno
import hashlib
import json
import os
import threading
from array import array
from collections.abc import Iterable
from pathlib import Path
from typing import Any, BinaryIO

from ..application.answers import AnswerEntry, RenderedAnswer
from ..domain.analysis.measure_catalog import MEASURE_BY_ID
from ..domain.analysis.series import Samples
from ..domain.analysis.span import TripIndicators
from ..domain.analysis.statistics import ValueBins
from ..domain.analysis.totals import MeasureMoments, TripTotals
from ..domain.trips import Silence, TripDescription, TripList

CACHE_DIR = ".cache"


class TripCache:
    """One file per trip file and kind of result, in `<sessions>/.cache/`: a restart recomputes nothing.

    An entry is valid for one version of the trip file and one version of the code that computes it: the key holds the
    file's stamp (date and size) and the fingerprint of the code, so a change to either makes it stale. Whoever may
    write the folder fills it (the laptop dashboard, the NAS reception service); a read-only folder (the NAS dashboard)
    is only read. A missing, unreadable or stale entry is a miss, never an error.

    Two forms: JSON (`.json`), or raw bytes after a first line of JSON (`.bin`).
    """

    def __init__(self, root: Path, code: str) -> None:
        self.folder = root / CACHE_DIR
        self.writable = True
        self._code = code

    def get(self, file: str, kind: str, key: str) -> Any | None:
        """The stored value if it was written for this key and this code, otherwise None."""
        try:
            entry = json.loads(self.json_path(file, kind).read_bytes())
        except (OSError, ValueError):
            return None
        if not isinstance(entry, dict) or entry.get("key") != self._full(key):
            return None
        return entry.get("value")

    def put(self, file: str, kind: str, key: str, value: object) -> None:
        """Stores `value`."""
        self._write(self.json_path(file, kind), json.dumps({"key": self._full(key), "value": value}).encode())

    def has_bytes(self, file: str, kind: str, key: str) -> bool:
        """True if `get_bytes` would find this entry."""
        found = self._open_bytes(file, kind, key)
        if found is None:
            return False
        found[1].close()
        return True

    def get_bytes(self, file: str, kind: str, key: str) -> tuple[Any, bytes] | None:
        """The note and the bytes stored for this key and this code, otherwise None."""
        found = self._open_bytes(file, kind, key)
        if found is None:
            return None
        note, stream = found
        with stream:
            return note, stream.read()

    def put_bytes(self, file: str, kind: str, key: str, note: object, payload: bytes) -> bool:
        """Stores `payload` with a short JSON `note`; False if it could not."""
        head = json.dumps({"key": self._full(key), "note": note}).encode()
        return self._write(self.bytes_path(file, kind), head + b"\n" + payload)

    def purge(self, files: set[str]) -> int:
        """Removes the entries of trip files no longer in `files`, and temporary files left by a crash."""
        if not self.writable or not self.folder.is_dir():
            return 0
        removed = 0
        for path in self.folder.iterdir():
            if path.name.startswith(".") or path.name.rsplit(".", 2)[0] not in files:
                with contextlib.suppress(OSError):
                    path.unlink()
                    removed += 1
        return removed

    def json_path(self, file: str, kind: str) -> Path:
        """Where a JSON entry is kept."""
        return self.folder / f"{file}.{kind}.json"

    def bytes_path(self, file: str, kind: str) -> Path:
        """Where an entry of raw bytes is kept."""
        return self.folder / f"{file}.{kind}.bin"

    def _full(self, key: str) -> str:
        return f"{key}/{self._code}"

    def _open_bytes(self, file: str, kind: str, key: str) -> tuple[Any, BinaryIO] | None:
        """The note of an entry written for this key and this code, and the file placed at its bytes."""
        try:
            stream = self.bytes_path(file, kind).open("rb")
        except OSError:
            return None
        try:
            head = json.loads(stream.readline())
            if isinstance(head, dict) and head.get("key") == self._full(key):
                return head["note"], stream
        except (OSError, ValueError, KeyError):
            pass
        stream.close()
        return None

    def _write(self, target: Path, content: bytes) -> bool:
        """False if it failed; a folder that cannot be written (read-only mount, rights) stops further attempts."""
        if not self.writable:
            return False
        temp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}")
        try:
            self.folder.mkdir(exist_ok=True)
            temp.write_bytes(content)
            temp.replace(target)
        except OSError as exc:
            with contextlib.suppress(OSError):
                temp.unlink()
            if isinstance(exc, PermissionError) or exc.errno == errno.EROFS:
                self.writable = False
            return False
        return True


class AnswerStore:
    """Keeps the compressed answers, as they are sent."""

    def __init__(self, cache: TripCache) -> None:
        self._cache = cache

    def has(self, entry: AnswerEntry) -> bool:
        """Whether this very answer is kept."""
        return self._cache.has_bytes(*entry)

    def read(self, entry: AnswerEntry) -> RenderedAnswer | None:
        """The answer, if it is kept."""
        found = self._cache.get_bytes(*entry)
        return None if found is None else RenderedAnswer(*found)

    def save(self, entry: AnswerEntry, answer: RenderedAnswer) -> bool:
        """Keeps the answer. False if it could not."""
        return self._cache.put_bytes(*entry, answer.etag, answer.compressed)

    def keep_only(self, subjects: set[str]) -> None:
        """Removes everything computed about other subjects."""
        self._cache.purge(subjects)


class CodeFingerprint:
    """A short hash of some modules, given one by one or by folder: changes with any edit of one of them."""

    def __init__(self, code: Iterable[Path]) -> None:
        self.files = [file for path in code for file in (sorted(path.glob("*.py")) if path.is_dir() else [path])]

    def value(self) -> str:
        """The hash, as hexadecimal digits."""
        digest = hashlib.sha256()
        for path in self.files:
            digest.update(path.name.encode() + b"\0" + path.read_bytes())
        return digest.hexdigest()[:16]


INFO = "info"
NOT_OF_THE_FILE = ("raw_path", "stale_defs")  # they depend on the folder and the definitions: found again each time


class DescriptionStore:
    """Keeps the description of each trip file."""

    def __init__(self, cache: TripCache) -> None:
        self._cache = cache

    def find(self, file: str, key: str) -> TripDescription | None:
        """The description kept under this key."""
        stored = self._cache.get(file, INFO, key)
        if stored is None:
            return None
        silenced = [
            Silence(silence["kind"], silence["request"], silence["signal"], silence["from"], silence["to"])
            for silence in stored["silenced"]
        ]
        return TripDescription(**{**stored, "silenced": silenced})

    def save(self, file: str, key: str, description: TripDescription) -> None:
        """Keeps a description."""
        form = description.to_json()
        self._cache.put(file, INFO, key, {name: form[name] for name in form if name not in NOT_OF_THE_FILE})


SERIES = "series"


class SeriesStore:
    """Keeps samples as plain numbers: read back several times faster than from a database."""

    def __init__(self, cache: TripCache) -> None:
        self._cache = cache

    def has(self, trip: TripDescription) -> bool:
        """Whether the samples of this version of the trip are kept."""
        return self._cache.has_bytes(trip.file, SERIES, trip.stamp)

    def find(self, trip: TripDescription) -> Samples | None:
        """The samples of this version of the trip, if they were kept."""
        found = self._cache.get_bytes(trip.file, SERIES, trip.stamp)
        if found is None:
            return None
        lengths, payload = found
        values = array("d")
        values.frombytes(payload)
        samples: Samples = {}
        at = 0
        for name, count in lengths:
            samples[name] = (values[at : at + count], values[at + count : at + 2 * count])
            at += 2 * count
        return samples

    def save(self, trip: TripDescription, samples: Samples) -> bool:
        """Keeps the samples. False if it could not."""
        values = array("d")
        for ts, vs in samples.values():
            values.extend(ts)
            values.extend(vs)
        lengths = [(name, len(ts)) for name, (ts, _) in samples.items()]
        return self._cache.put_bytes(trip.file, SERIES, trip.stamp, lengths, values.tobytes())


class TotalsCodec:
    """Writes a summary as JSON, reads it back: map cells and value bins become lists, their keys are not strings."""

    @staticmethod
    def to_json(totals: TripTotals) -> dict[str, Any]:
        """The JSON form of `totals`."""
        return {
            **vars(totals),
            "kpis": vars(totals.kpis),
            "heat": [[column, row, seconds] for (column, row), seconds in totals.heat.items()],
            "measures": {
                ident: {**vars(moments), "bins": list(moments.bins.cells.items())}
                for ident, moments in totals.measures.items()
            },
        }

    @staticmethod
    def from_json(stored: dict[str, Any]) -> TripTotals:
        """The summary written by `to_json`."""
        measures = {}
        for ident, moments in stored["measures"].items():
            bins = ValueBins(ValueBins.step_of(MEASURE_BY_ID[ident]), dict(moments["bins"]))
            measures[ident] = MeasureMoments(**{**moments, "bins": bins})
        heat = {(column, row): seconds for column, row, seconds in stored["heat"]}
        return TripTotals(**{**stored, "kpis": TripIndicators(**stored["kpis"]), "heat": heat, "measures": measures})


TOTALS = "totals"


class TotalsStore:
    """Keeps the summary of each trip: a few KB, in memory as long as this version of the trip exists."""

    def __init__(self, cache: TripCache) -> None:
        self._cache = cache
        self._memory: dict[tuple[str, str], TripTotals] = {}
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._memory)

    def find(self, trip: TripDescription) -> TripTotals | None:
        """The summary of this version of the trip, if it was kept."""
        with self._lock:
            found = self._memory.get(trip.version)
        if found is not None:
            return found
        stored = self._cache.get(trip.file, TOTALS, trip.stamp)
        if stored is None:
            return None
        return self._remember(trip, TotalsCodec.from_json(stored))

    def save(self, trip: TripDescription, totals: TripTotals) -> None:
        """Keeps a summary."""
        self._cache.put(trip.file, TOTALS, trip.stamp, TotalsCodec.to_json(totals))
        self._remember(trip, totals)

    def forget_others(self, trips: TripList) -> None:
        """Frees the memory of the trips recomputed or deleted."""
        wanted = {trip.version for trip in trips}
        with self._lock:
            self._memory = {version: totals for version, totals in self._memory.items() if version in wanted}

    def _remember(self, trip: TripDescription, totals: TripTotals) -> TripTotals:
        with self._lock:
            self._memory[trip.version] = totals
        return totals
