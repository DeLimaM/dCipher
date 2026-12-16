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
from pathlib import Path
from typing import Any

CACHE_DIR = ".cache"
# The modules whose code shapes what is stored: trip description and reading (sessions, tripdb), totals
# and what they use.
CODE_FILES = (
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
    """One JSON file per trip file and kind of result, written atomically."""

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
        """Stores `value`; a folder that cannot be written (read-only mount, rights) stops further attempts."""
        if not self.writable:
            return
        target = self._path(file, kind)
        temp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}")
        try:
            self.folder.mkdir(exist_ok=True)
            temp.write_text(json.dumps({"key": f"{key}/{self.code}", "value": value}), encoding="utf-8")
            temp.replace(target)
        except OSError as exc:
            with contextlib.suppress(OSError):
                temp.unlink()
            if isinstance(exc, PermissionError) or exc.errno == errno.EROFS:
                self.writable = False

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
