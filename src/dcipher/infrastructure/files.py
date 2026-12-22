"""Files written whole, or line by line."""

import json
import os
from os import SEEK_END
from pathlib import Path
from typing import Any


class AtomicFile:
    """A file whose content is replaced in one go: after a power cut, it holds the old content or the new one."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def write(self, content: bytes) -> None:
        """Replaces the content, once the new one is on the disk."""
        temporary = self.path.with_name(f".{self.path.name}.tmp")
        with temporary.open("wb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(self.path)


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
        return self._objects(lines)

    def read_end(self, size: int) -> list[dict[str, Any]]:
        """The objects of the last `size` bytes, a line cut at the start left out: a long file stays quick to read."""
        try:
            with self.path.open("rb") as file:
                start = max(0, file.seek(0, SEEK_END) - size)
                file.seek(start)
                lines = file.read().decode("utf-8", "replace").splitlines()
        except OSError:
            return []
        return self._objects(lines[1:] if start else lines)

    @classmethod
    def _objects(cls, lines: list[str]) -> list[dict[str, Any]]:
        values = [cls._parse(line) for line in lines]
        return [value for value in values if isinstance(value, dict)]

    def add(self, value: dict[str, Any]) -> None:
        """Adds one line at the end."""
        with self.path.open("a", encoding="utf-8") as file:
            file.write(self._line(value))

    def replace(self, values: list[dict[str, Any]]) -> None:
        """Replaces the whole file."""
        AtomicFile(self.path).write("".join(self._line(value) for value in values).encode())

    @staticmethod
    def _line(value: dict[str, Any]) -> str:
        return json.dumps(value, ensure_ascii=False) + "\n"

    @staticmethod
    def _parse(line: str) -> Any:
        try:
            return json.loads(line)
        except ValueError:
            return None
