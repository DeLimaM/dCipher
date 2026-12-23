"""Requests, responses, and who may ask."""

import gzip
import hashlib
import hmac
import ipaddress
import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from email.message import Message
from http import HTTPStatus
from typing import Any, BinaryIO, Self


class Disconnected(Exception):
    """The client went away during the request body: nothing is answered."""


class HttpError(Exception):
    """A refusal: sent as `{"error": message}` with this status and these headers."""

    def __init__(self, status: HTTPStatus, message: str, headers: Mapping[str, str] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.headers = dict(headers or {})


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


JSON_TYPE = "application/json; charset=utf-8"
TEXT_TYPE = "text/plain; charset=utf-8"
BINARY_TYPE = "application/octet-stream"
GZIP_MIN_BYTES = 1024
GZIP_LEVEL_ON_THE_FLY = 1  # recomputed on each request
# Always revalidated by the browser (ETag); the compressed form depends on Accept-Encoding.
REVALIDATED = {"Cache-Control": "no-cache", "Vary": "Accept-Encoding"}


def content_tag(body: bytes) -> str:
    """The entity tag of this content."""
    return hashlib.blake2b(body, digest_size=12).hexdigest()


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
        return cls(body, content_type=content_type, etag=content_tag(body), gz=gz)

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


@dataclass(frozen=True)
class Route:
    """`method` and `pattern` (whole path; groups become `Request.params`) served by `handler`.

    `scope`: the token scope required, None for a public route.
    """

    method: str
    pattern: str
    handler: Callable[[Request], Response]
    scope: str | None = None

    def match(self, path: str) -> tuple[str, ...] | None:
        """The path groups if this route serves `path`."""
        found = re.fullmatch(self.pattern, path)
        return found.groups() if found else None


Network = ipaddress.IPv4Network | ipaddress.IPv6Network


@dataclass(frozen=True)
class Access:
    """Who may talk to a service.

    `networks`: client addresses accepted (empty: all). `hosts`: names accepted in the `Host` header (empty: all).
    `tokens`: bearer token → scopes it grants.
    """

    networks: tuple[Network, ...] = ()
    hosts: frozenset[str] = frozenset()
    tokens: dict[str, frozenset[str]] = field(default_factory=dict)

    def client_allowed(self, address: str) -> bool:
        """True if `address` belongs to one of the accepted networks."""
        if not self.networks:
            return True
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            return False
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        return any(ip in network for network in self.networks)

    def host_allowed(self, host: str) -> bool:
        """True if the `Host` header names this service."""
        if not self.hosts:
            return True
        name = host if host.endswith("]") else host.rsplit(":", 1)[0]
        return name in self.hosts

    def scopes(self, authorization: str) -> frozenset[str]:
        """Scopes of the bearer token in an `Authorization` header; empty for an unknown one."""
        given = authorization.encode()
        for token, scopes in self.tokens.items():
            if hmac.compare_digest(given, f"Bearer {token}".encode()):
                return scopes
        return frozenset()


def parse_networks(specs: Iterable[str]) -> tuple[Network, ...]:
    """The networks of `--allow-from` values (`100.64.0.0/10`, `127.0.0.1`)."""
    return tuple(ipaddress.ip_network(spec, strict=False) for spec in specs)
