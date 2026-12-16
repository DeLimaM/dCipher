"""A refused request."""

from collections.abc import Mapping
from http import HTTPStatus


class HttpError(Exception):
    """A refusal: sent as `{"error": message}` with this status and these headers."""

    def __init__(self, status: HTTPStatus, message: str, headers: Mapping[str, str] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.headers = dict(headers or {})
