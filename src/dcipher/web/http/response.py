"""An HTTP response, as controllers return it."""

import gzip
import hashlib
import json
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any, Self

from .request import Request

JSON_TYPE = "application/json; charset=utf-8"
TEXT_TYPE = "text/plain; charset=utf-8"
BINARY_TYPE = "application/octet-stream"
GZIP_MIN_BYTES = 1024
GZIP_LEVEL_ON_THE_FLY = 1  # recomputed on each request
# Always revalidated by the browser (ETag); the compressed form depends on Accept-Encoding.
REVALIDATED = {"Cache-Control": "no-cache", "Vary": "Accept-Encoding"}


@dataclass
class Response:
    """A response. `gz`: compressed body sent instead when the client accepts gzip; alone, `body` is read from it for
    the others."""

    body: bytes = b""
    status: HTTPStatus = HTTPStatus.OK
    content_type: str = JSON_TYPE
    etag: str = ""
    gz: bytes | None = None
    headers: dict[str, str] = field(default_factory=dict)

    @classmethod
    def json(cls, value: Any, status: HTTPStatus = HTTPStatus.OK, etag: str = "") -> Self:
        """`value` as JSON."""
        return cls(json.dumps(value, ensure_ascii=False).encode(), status, JSON_TYPE, etag)

    @classmethod
    def text(cls, body: str, etag: str, headers: dict[str, str] | None = None) -> Self:
        """Plain text: the form the board reads."""
        return cls(body.encode(), content_type=TEXT_TYPE, etag=etag, headers=headers or {})

    @classmethod
    def hashed(cls, body: bytes, content_type: str, level: int | None) -> Self:
        """A response revalidated by its hash: compressed at `level` if worth it (None: never)."""
        gz = gzip.compress(body, level, mtime=0) if level is not None and len(body) >= GZIP_MIN_BYTES else None
        etag = hashlib.blake2b(body, digest_size=12).hexdigest()
        return cls(body, content_type=content_type, etag=etag, gz=gz)

    @classmethod
    def revalidated_json(cls, request: Request, value: Any) -> Self:
        """`value` as JSON, revalidated by its hash and compressed if the client accepts it."""
        level = GZIP_LEVEL_ON_THE_FLY if request.accepts_gzip() else None
        response = cls.hashed(json.dumps(value, ensure_ascii=False).encode(), JSON_TYPE, level)
        response.headers.update(REVALIDATED)
        return response

    def size(self) -> int:
        """Bytes held in memory: body and compressed body."""
        return len(self.body) + len(self.gz or b"")
