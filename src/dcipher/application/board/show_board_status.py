"""Action: tell how the board is doing."""

from ...domain.board.board_status import BoardStatus
from ..ports.board_status_repository import BoardStatusRepository


class ShowBoardStatus:
    """Gives the last status of the board."""

    def __init__(self, last_status: BoardStatusRepository) -> None:
        self._last_status = last_status

    def execute(self) -> BoardStatus | None:
        """The last status, None if the board never sent any."""
        return self._last_status.read()
