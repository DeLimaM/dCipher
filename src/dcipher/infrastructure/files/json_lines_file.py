"""A file of JSON lines."""

import json
from os import SEEK_END
from pathlib import Path
from typing import Any

from .atomic_file import AtomicFile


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
