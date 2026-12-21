"""Controller: the browser asks for the state of the board."""

import time

from ....application.board.show_board_status import ShowBoardStatus
from ...http.request import Request
from ...http.response import Response
from .board_presenter import BoardPresenter


class BoardController:
    """Answers with the state of the board: `GET /api/board`."""

    def __init__(self, show_board_status: ShowBoardStatus, presenter: BoardPresenter) -> None:
        self._show_board_status = show_board_status
        self._presenter = presenter

    def get(self, request: Request) -> Response:
        """The state of the board, as the dashboard shows it."""
        status, upload = self._show_board_status.execute()
        return Response.revalidated_json(request, self._presenter.present(status, upload, time.time()))
