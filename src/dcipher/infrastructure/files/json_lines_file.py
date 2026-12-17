"""A file of JSON lines."""

import json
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
        values = [self._parse(line) for line in lines]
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
