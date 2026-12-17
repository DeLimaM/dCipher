"""An HTTP request, as controllers see it."""

from dataclasses import dataclass
from email.message import Message
from http import HTTPStatus
from typing import BinaryIO

from .disconnected import Disconnected
from .http_error import HttpError

READ_CHUNK = 65536


@dataclass
class Request:
    """What a controller needs from the request; the body is read on demand."""

    method: str
    path: str
    params: tuple[str, ...]
    query: dict[str, list[str]]
    headers: Message
    client: str
    started: float  # time the request arrived, before its body
    stream: BinaryIO
    body_read: bool = False

    def arg(self, name: str, default: str | None = None) -> str:
        """Query parameter `name`; 400 if missing and no default."""
        values = self.query.get(name)
        if values:
            return values[0]
        if default is None:
            raise HttpError(HTTPStatus.BAD_REQUEST, f"{name} required")
        return default

    def int_arg(self, name: str, default: int | None = None, minimum: int = 0) -> int:
        """Integer query parameter, at least `minimum`; 400 otherwise."""
        try:
            value = int(self.arg(name, None if default is None else str(default)))
        except ValueError:
            raise HttpError(HTTPStatus.BAD_REQUEST, f"{name}: integer required") from None
        if value < minimum:
            raise HttpError(HTTPStatus.BAD_REQUEST, f"{name}: {minimum} at least")
        return value

    def length(self, limit: int) -> int:
        """Announced body size, between 1 and `limit`; 411 or 413 otherwise."""
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            raise HttpError(HTTPStatus.LENGTH_REQUIRED, "length required") from None
        if not 0 < length <= limit:
            raise HttpError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "length refused")
        return length

    def body(self, limit: int) -> bytes:
        """The whole body, `limit` bytes at most. `Disconnected` if the client stops sending."""
        left = self.length(limit)
        chunks = []
        while left:
            chunk = self.stream.read(min(left, READ_CHUNK))
            if not chunk:
                raise Disconnected
            chunks.append(chunk)
            left -= len(chunk)
        self.body_read = True
        return b"".join(chunks)

    def if_none_match(self) -> set[str]:
        """Entity tags the client already holds, without quotes nor weak marker."""
        raw = self.headers.get("If-None-Match", "")
        return {tag.strip().removeprefix("W/").strip('"') for tag in raw.split(",") if tag.strip()}

    def accepts_gzip(self) -> bool:
        """True if the client can read a compressed body."""
        return "gzip" in self.headers.get("Accept-Encoding", "")
