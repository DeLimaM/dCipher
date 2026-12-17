"""Port: a history drawn from the board's statuses."""

from typing import Protocol

from ...domain.board.board_status import BoardStatus


class BoardJournal(Protocol):
    """Keeps a part of each status it is given, where the last status would erase it."""

    def add(self, status: BoardStatus) -> None:
        """Adds what this journal keeps of `status`."""
