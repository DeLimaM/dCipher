"""Controller: the board downloads its settings."""

from http import HTTPStatus

from ...application.ports.board_config_repository import BoardConfigRepository
from ..http.http_error import HttpError
from ..http.request import Request
from ..http.response import Response


class BoardConfigController:
    """Serves the settings of the board, secrets included, never written to the logs: `GET /api/config?format=text`."""

    def __init__(self, settings: BoardConfigRepository) -> None:
        self._settings = settings

    def get(self, request: Request) -> Response:
        """The settings, as text only: no JSON, so that no other client is tempted to read the secrets."""
        if request.arg("format", "") != "text":
            raise HttpError(HTTPStatus.BAD_REQUEST, "format: text")
        current, error = self._settings.current()
        if error:
            raise HttpError(HTTPStatus.SERVICE_UNAVAILABLE, error)
        if current is None:
            raise HttpError(HTTPStatus.NOT_FOUND, "no settings for the board")
        return Response.text(current.text, current.etag, {"Cache-Control": "no-store"})
