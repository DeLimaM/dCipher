"""A recording read from its file."""

from collections.abc import Iterator
from pathlib import Path

from ...domain.trip.trip_event import TripEvent
from ...domain.trip.trip_frame import TripFrame
from .trip_parser import HEADER, TripParser
from .trip_stream import TripStream

READ_BLOCK = 1 << 20  # reading a file in blocks: memory use does not depend on the size of a capture


class TripReader:
    """A file in the board format, read in blocks. `limit`: only its first bytes.

    `truncated` is, once reading is finished, what `TripParser.parse` would give on the same content.
    """

    def __init__(self, path: Path, limit: int | None = None) -> None:
        self.path = path
        self.limit = limit
        with path.open("rb") as fh:
            self.header = TripParser.header(fh.read(HEADER.size))
        self.truncated = False

    def __iter__(self) -> Iterator[TripFrame | TripEvent]:
        stream = TripStream()
        left = self.limit
        with self.path.open("rb") as fh:
            while left is None or left > 0:
                block = fh.read(READ_BLOCK if left is None else min(READ_BLOCK, left))
                if not block:
                    break
                if left is not None:
                    left -= len(block)
                yield from stream.feed(block)
        self.truncated = stream.pending > 0
