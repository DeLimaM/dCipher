"""Action: tell how the board is doing."""

from ...domain.board.board_status import BoardStatus
from ...domain.board.upload_run import UploadRun
from ..ports.board_status_repository import BoardStatusRepository
from ..ports.upload_history import UploadHistory


class ShowBoardStatus:
    """Gives the last status of the board and its last upload."""

    def __init__(self, last_status: BoardStatusRepository, uploads: UploadHistory) -> None:
        self._last_status = last_status
        self._uploads = uploads

    def execute(self) -> tuple[BoardStatus | None, UploadRun | None]:
        """The last status and the last upload, None for what the board never sent."""
        return self._last_status.read(), self._uploads.last_upload()
