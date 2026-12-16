"""Per-trip results kept on disk next to the trips (`<sessions>/.cache/`): a restart recomputes nothing.

An entry is valid for one version of the trip file and one version of the code that computes it: the key holds the
file's stamp (date and size) and a fingerprint of the modules listed in CODE_FILES, so a change to either makes it
stale. Whoever may write the folder fills it (the laptop dashboard, the NAS reception service); a read-only folder (the
NAS dashboard) is only read. A missing, unreadable or stale entry is a miss, never an error.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import json
import os
import threading
from array import array
from pathlib import Path
from typing import Any, BinaryIO

from .measures import Series

CACHE_DIR = ".cache"
# The modules whose code shapes what is stored: answers, trip description and reading (sessions, tripdb), totals and
# what they use.
CODE_FILES = (
    "answers.py",
    "sessions.py",
    "tripdb.py",
    "analysis.py",
    "timeseries.py",
    "fuelcounter.py",
    "distributions.py",
    "measures.py",
    "tripcache.py",
)


def code_fingerprint() -> str:
    """Short hash of CODE_FILES: changes with any edit of the code that computes the stored results."""
    digest = hashlib.sha256()
    here = Path(__file__).parent
    for name in CODE_FILES:
        digest.update((here / name).read_bytes())
    return digest.hexdigest()[:16]


class TripCache:
    """One file per trip file and kind of result, written atomically: JSON (`.json`), or raw bytes after a first line
    of JSON (`.bin`)."""

    def __init__(self, root: Path) -> None:
        self.folder = root / CACHE_DIR
        self.code = code_fingerprint()
        self.writable = True

    def _path(self, file: str, kind: str) -> Path:
        return self.folder / f"{file}.{kind}.json"

    def get(self, file: str, kind: str, key: str) -> Any | None:
        """The stored value if it was written for this key and this code, otherwise None."""
        try:
            entry = json.loads(self._path(file, kind).read_bytes())
        except (OSError, ValueError):
            return None
        if not isinstance(entry, dict) or entry.get("key") != f"{key}/{self.code}":
            return None
        return entry.get("value")

    def put(self, file: str, kind: str, key: str, value: Any) -> None:
        """Stores `value`."""
        self._write(self._path(file, kind), json.dumps({"key": f"{key}/{self.code}", "value": value}).encode())

    # ---------------------------------------------------------------- raw bytes ----

    def _bytes_path(self, file: str, kind: str) -> Path:
        return self.folder / f"{file}.{kind}.bin"

    def _open_bytes(self, file: str, kind: str, key: str) -> tuple[Any, BinaryIO] | None:
        """The note of an entry written for this key and this code, and the file placed at its bytes."""
        try:
            stream = self._bytes_path(file, kind).open("rb")
        except OSError:
            return None
        try:
            head = json.loads(stream.readline())
            if isinstance(head, dict) and head.get("key") == f"{key}/{self.code}":
                return head["note"], stream
        except (OSError, ValueError, KeyError):
            pass
        stream.close()
        return None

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

    def put_bytes(self, file: str, kind: str, key: str, note: Any, payload: bytes) -> bool:
        """Stores `payload` with a short JSON `note`; False if it could not."""
        head = json.dumps({"key": f"{key}/{self.code}", "note": note}).encode()
        return self._write(self._bytes_path(file, kind), head + b"\n" + payload)

    def get_series(self, file: str, key: str) -> Series | None:
        """The samples stored by `put_series`."""
        found = self.get_bytes(file, "series", key)
        if found is None:
            return None
        lengths, payload = found
        values = array("d")
        values.frombytes(payload)
        series: Series = {}
        at = 0
        for name, count in lengths:
            series[name] = (values[at : at + count].tolist(), values[at + count : at + 2 * count].tolist())
            at += 2 * count
        return series

    def put_series(self, file: str, key: str, series: Series) -> bool:
        """Stores the samples of a trip: read back several times faster than from its database. False if it could
        not."""
        values = array("d")
        for ts, vs in series.values():
            values.extend(ts)
            values.extend(vs)
        return self.put_bytes(
            file, "series", key, [(name, len(ts)) for name, (ts, _) in series.items()], values.tobytes()
        )

    # ------------------------------------------------------------------- folder ----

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
