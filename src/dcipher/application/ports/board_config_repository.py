"""Port: the settings of the board."""

from typing import Protocol

from ...domain.board.board_config import BoardConfig


class BoardConfigRepository(Protocol):
    """Gives the settings the board may receive."""

    def current(self) -> tuple[BoardConfig | None, str]:
        """(settings, "") ; (None, "") without any ; (None, error) if they are refused."""
