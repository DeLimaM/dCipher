"""Receiving the board's archive."""

import re
from dataclasses import dataclass
from typing import Protocol

from ..domain.dating import Arrival


class ArchiveFormatError(ValueError):
    """The chunk received is not a run of sectors from this card."""


@dataclass(frozen=True)
class ArchiveResult:
    """Outcome of a chunk received: next expected sector, sectors kept, already there, jumps in the sequence."""

    next_seq: int
    stored: int
    duplicate: int
    gaps: int


SECTOR_SIZE = 4096
CARD_ID = re.compile(r"^[0-9a-f]{8}$")


class ArchiveRepository(Protocol):
    """Keeps the sectors of the board's card."""

    def receive(self, card: str, first: int, body: bytes, arrival: Arrival) -> ArchiveResult:
        """Keeps the sectors of `body`, numbered from `first`, for card `card`; `arrival`: how they came.

        Raises ArchiveFormatError, without keeping anything, if one is wrong.
        """


class TripWorkshop(Protocol):
    """Makes the trips beside the requests."""

    def expect(self, card: str) -> None:
        """More of the archive of this card has arrived: its trips are to be brought up to date."""

    def upload_over(self) -> None:
        """The board has nothing more to send: no need to wait for its silence."""

    def stop(self) -> None:
        """Returns once the work under way is done."""
