"""Port: the wake-up records of the board."""

from typing import Protocol

from ...domain.board.wake_record import WakeRecord


class WakeRepository(Protocol):
    """Keeps one wake-up record per boot of the board."""

    def save(self, records: list[WakeRecord], received: str) -> int | None:
        """Keeps `records`, which arrived at `received`.

        Returns the highest sequence number now safe, None without any record: the board drops its own copies up to it.
        """
