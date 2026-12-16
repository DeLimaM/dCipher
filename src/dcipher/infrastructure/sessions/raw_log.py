"""The raw layer of a session."""

import threading
from collections.abc import Iterator
from pathlib import Path
from typing import TextIO

from .raw_frame import RawFrame


class RawLog:
    """Raw log written as frames arrive (candump format), shared by threads."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fh: TextIO = path.open("w", encoding="ascii")
        self._lock = threading.Lock()
        self.count = 0

    @staticmethod
    def read(path: Path) -> Iterator[RawFrame]:
        """Frames of a raw log; unreadable lines skipped."""
        with path.open(encoding="ascii", errors="replace") as file:
            for line in file:
                frame = RawFrame.of_line(line)
                if frame is not None:
                    yield frame

    def write(self, frame: RawFrame) -> None:
        """Appends one frame."""
        with self._lock:
            self._fh.write(frame.to_line())
            self.count += 1

    def flush(self) -> None:
        """Pushes what is buffered to the file."""
        with self._lock:
            self._fh.flush()

    def close(self) -> None:
        """Closes the file."""
        with self._lock:
            self._fh.close()
