"""Controller: the board sends its status."""

import json
import time
from http import HTTPStatus

from ...application.board.save_board_status import SaveBoardStatus
from ...core.web import HttpError, Request, Response, json_response
from ...domain.board.status_block import StatusBlock

MAX_BYTES = 8192


class DeviceController:
    """Receives the status of the board: `POST /api/device`."""

    def __init__(self, save_board_status: SaveBoardStatus) -> None:
        self._save_board_status = save_board_status

    def post(self, request: Request) -> Response:
        """Has the status kept, and acknowledges the wake-up records it carries."""
        acknowledged = self._save_board_status.execute(self._message(request), time.time())
        if acknowledged is None:
            return json_response({"ok": True})
        return json_response({"ok": True, "wakes_ack": acknowledged})

    def _message(self, request: Request) -> StatusBlock:
        try:
            message = json.loads(request.body(MAX_BYTES))
        except ValueError:
            message = None
        if not isinstance(message, dict):
            raise HttpError(HTTPStatus.BAD_REQUEST, "JSON object expected")
        return StatusBlock(message)
