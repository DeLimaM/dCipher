"""Port: the whole-bus archive."""

import re
from typing import Protocol

from .archive_result import ArchiveResult

# What a chunk is made of.
SECTOR_SIZE = 4096
CARD_ID = re.compile(r"^[0-9a-f]{8}$")


class ArchiveRepository(Protocol):
    """Keeps the sectors of the board's card."""

    def receive(self, card: str, first: int, body: bytes) -> ArchiveResult:
        """Keeps the sectors of `body`, numbered from `first`, for card `card`.

        Raises ArchiveFormatError, without keeping anything, if one is wrong.
        """
