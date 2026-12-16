"""Controller: the board downloads a table."""

from http import HTTPStatus

from ..http.http_error import HttpError
from ..http.request import Request
from ..http.response import Response
from .board_table import BoardTable


class TableController:
    """Serves one table: what to ask the car (`GET /api/poll`), or how to decode the dashboard (`GET /api/decode`).

    `format=text`: the form read by the board, same content and same ETag as the JSON.
    """

    def __init__(self, table: BoardTable | None, error: str) -> None:
        """`error`: why there is no table."""
        self._table = table
        self._error = error

    def get(self, request: Request) -> Response:
        """The table, in the form asked."""
        form = request.arg("format", "json")
        if form not in ("json", "text"):
            raise HttpError(HTTPStatus.BAD_REQUEST, "format: json or text")
        if self._table is None:
            raise HttpError(HTTPStatus.SERVICE_UNAVAILABLE, self._error)
        if form == "text":
            return Response.text(self._table.to_text(), self._table.etag)
        return Response.json(self._table.to_json(), etag=self._table.etag)
