"""Files written whole, or line by line."""

import json
import os
import threading
from collections.abc import Callable
from os import SEEK_END
from pathlib import Path
from typing import Any


def write_atomically(path: Path, content: bytes) -> None:
    """Replaces the content of a file in one go: after a power cut, it holds the old content or the new one."""
    temporary = path.with_name(f".{path.name}.tmp")
    with temporary.open("wb") as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())
    temporary.replace(path)


class FolderFiles:
    """Reads the files of one folder by name."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def version(self, name: str) -> tuple[int, int]:
        """Date and size of the file."""
        stat = (self._folder / name).stat()
        return stat.st_mtime_ns, stat.st_size

    def read(self, name: str) -> bytes:
        """The content of the file."""
        return (self._folder / name).read_bytes()


class WatchedFile[T]:
    """What a file holds, read again when it changes (date or size): no restart needed. Shared by the server's threads.

    `parse` raises ValueError on a content it refuses; `refused` receives the reason, once per version of the file.
    """

    def __init__(self, path: Path, parse: Callable[[bytes], T], refused: Callable[[str], None]) -> None:
        self._path = path
        self._parse = parse
        self._refused = refused
        self._lock = threading.Lock()
        self._seen: tuple[int, int] | None = None
        self._content: T | None = None
        self._error = ""

    def current(self) -> tuple[T | None, str]:
        """(content, "") ; (None, "") without a file ; (None, error) if the file is refused."""
        with self._lock:
            try:
                info = os.stat(self._path)
            except FileNotFoundError:
                self._seen, self._content, self._error = None, None, ""
                return None, ""
            stamp = (info.st_mtime_ns, info.st_size)
            if stamp != self._seen:
                self._seen = stamp
                self._read()
            return self._content, self._error

    def _read(self) -> None:
        self._content, self._error = None, ""
        try:
            self._content = self._parse(self._path.read_bytes())
        except (OSError, UnicodeDecodeError) as error:  # its text could quote the content, which may be secret
            self._error = type(error).__name__
        except ValueError as error:
            self._error = str(error)
        if self._error:
            self._refused(self._error)


class JsonLinesFile:
    """A text file that holds one JSON object per line."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def read(self) -> list[dict[str, Any]]:
        """The objects of the file, damaged lines left out; none if the file is missing."""
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        return _objects(lines)

    def read_end(self, size: int) -> list[dict[str, Any]]:
        """The objects of the last `size` bytes, a line cut at the start left out: a long file stays quick to read."""
        try:
            with self.path.open("rb") as file:
                start = max(0, file.seek(0, SEEK_END) - size)
                file.seek(start)
                lines = file.read().decode("utf-8", "replace").splitlines()
        except OSError:
            return []
        return _objects(lines[1:] if start else lines)

    def add(self, value: dict[str, Any]) -> None:
        """Adds one line at the end."""
        with self.path.open("a", encoding="utf-8") as file:
            file.write(_line(value))

    def replace(self, values: list[dict[str, Any]]) -> None:
        """Replaces the whole file."""
        write_atomically(self.path, "".join(_line(value) for value in values).encode())


def _objects(lines: list[str]) -> list[dict[str, Any]]:
    values = [_parse(line) for line in lines]
    return [value for value in values if isinstance(value, dict)]


def _line(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False) + "\n"


def _parse(line: str) -> Any:
    try:
        return json.loads(line)
    except ValueError:
        return None
