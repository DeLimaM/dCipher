"""Port: what the archive just wrote."""

from typing import NamedTuple


class WrittenPiece(NamedTuple):
    """`data` written at `offset` in the file of the capture `capture` (its name without `.bin`)."""

    capture: str
    offset: int
    data: bytes
