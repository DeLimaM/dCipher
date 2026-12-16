"""The whole-bus archive on the disk."""

import threading
from pathlib import Path

from ...application.ports.archive_result import ArchiveResult
from .archive_state import ArchiveState
from .chunk_writer import ChunkWriter
from .sector_parser import SectorParser

STATE = "state.json"


class ArchiveStore:
    """Archive sectors received from the board, one folder per card.

    Each capture (first sector flagged) becomes a file in the board's trip format, unfiltered:
    `<number of the first sector>.bin`. A gap in the numbers (sectors overwritten or unreadable on the board) closes
    the current capture: the continuation, without its start, could not be read.

    Sending a chunk already received again changes nothing: the acknowledgement may have been lost. A cut between
    writing the data and writing the state is repaired on the next chunk (file brought back to the size recorded in the
    state).
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self._lock = threading.Lock()

    def receive(self, card: str, first: int, body: bytes) -> ArchiveResult:
        """Stores the sectors of `body`, numbered from `first`, for card `card`; nothing is written if one is wrong."""
        sectors = SectorParser.of_card(card).parse_chunk(first, body)
        with self._lock:
            folder = self.root / card
            folder.mkdir(parents=True, exist_ok=True)
            state = ArchiveState.read(folder / STATE)
            result = ChunkWriter(folder, state).write(sectors)
            state.save(folder / STATE)
            return result
