"""Port: the last status of the board."""

from typing import Protocol

from ...domain.board.board_status import BoardStatus


class BoardStatusRepository(Protocol):
    """Keeps the last status of the board."""

    def read(self) -> BoardStatus | None:
        """The last status kept, None if there is none or if it cannot be read."""

    def save(self, status: BoardStatus) -> None:
        """Keeps `status` in place of the previous one."""
