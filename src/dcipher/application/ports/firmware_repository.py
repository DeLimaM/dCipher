"""Port: the published firmware."""

from typing import Protocol

from ...domain.board.firmware_image import FirmwareImage


class FirmwareRepository(Protocol):
    """Gives the image offered to the board over the air."""

    def current(self) -> tuple[FirmwareImage | None, str]:
        """(image, "") ; (None, "") without any ; (None, error) if it is refused."""
