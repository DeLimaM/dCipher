"""Per-trip results kept on disk next to the trips."""

import contextlib
import errno
import json
import os
import threading
from pathlib import Path
from typing import Any, BinaryIO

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
