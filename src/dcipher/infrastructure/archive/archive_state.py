"""Where the archive of one card stands."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from ..files.atomic_file import AtomicFile


@dataclass
class ArchiveState:
    """Next sector expected, capture being written, and what was lost on the way."""

    next: int | None = None
    open: str | None = None  # file of the capture being written
    size: int = 0  # bytes of it that are safe
    session: int = 0
    gaps: int = 0
    orphans: int = 0  # sectors left out: the start of their capture is missing

    @classmethod
    def read(cls, path: Path) -> ArchiveState:
        """The state kept in `path`, a new one if the file is missing."""
        return cls(**json.loads(path.read_text(encoding="utf-8"))) if path.exists() else cls()

    def save(self, path: Path) -> None:
        """Keeps the state in `path`."""
        AtomicFile(path).write(json.dumps(asdict(self)).encode())

    def open_capture(self, name: str, session: int) -> None:
        """A new capture starts, in the file `name`."""
        self.open, self.size, self.session = name, 0, session

    def close_capture(self) -> None:
        """The current capture receives nothing more."""
        self.open, self.size, self.session = None, 0, 0
