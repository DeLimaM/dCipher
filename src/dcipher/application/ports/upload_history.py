"""Port: the past uploads of the board."""

from typing import Protocol

from ...domain.board.upload_run import UploadRun


class UploadHistory(Protocol):
    """Remembers how the uploads of the board went."""

    def last_upload(self) -> UploadRun | None:
        """The last upload, finished or not; None if none is remembered."""
