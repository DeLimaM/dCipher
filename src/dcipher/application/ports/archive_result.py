"""Port: outcome of a chunk of the archive."""

from dataclasses import dataclass

from .written_piece import WrittenPiece


@dataclass(frozen=True)
class ArchiveResult:
    """Outcome of a chunk received: next expected sector, sectors kept, already there, jumps in the sequence."""

    next_seq: int
    stored: int
    duplicate: int
    gaps: int
    written: tuple[WrittenPiece, ...] = ()
