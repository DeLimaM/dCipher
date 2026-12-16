"""A file replaced whole."""

import os
from pathlib import Path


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
