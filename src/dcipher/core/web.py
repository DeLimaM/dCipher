"""HTTP layer shared by the dashboard and the reception service: routes, access control, responses.

A service is a list of `Route`s and an `Access` policy. The handler built by `make_handler` checks, in this order: the
client address (`Access.networks`), the `Host` header (`Access.hosts`, against DNS rebinding), the route, then the
token and its scope (`Access.tokens`). Handlers receive a `Request` and return a `Response`; they raise `HttpError`
for a refusal. Adding an endpoint: one function and one `Route`. Standard library only.
"""

from __future__ import annotations

import gzip
import hashlib
import hmac
import ipaddress
import json
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from email.message import Message
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from typing import Any, BinaryIO, cast
from urllib.parse import parse_qs, urlsplit

JSON_TYPE = "application/json; charset=utf-8"


TEXT_TYPE = "text/plain; charset=utf-8"
BINARY_TYPE = "application/octet-stream"


GZIP_MIN_BYTES = 1024


GZIP_LEVEL_ON_THE_FLY = 1  # recomputed on each request


# Always revalidated by the browser (ETag); the compressed form depends on Accept-Encoding.
REVALIDATED = {"Cache-Control": "no-cache", "Vary": "Accept-Encoding"}


READ_CHUNK = 65536


Network = ipaddress.IPv4Network | ipaddress.IPv6Network


class HttpError(Exception):
    """A refusal: sent as `{"error": message}` with this status."""

    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class Disconnected(Exception):
    """The client went away during the request body: nothing is answered."""


@dataclass
class Request:
    """What a route handler needs from the request; the body is read on demand."""

    method: str
    path: str
    params: tuple[str, ...]
    query: dict[str, list[str]]
    headers: Message
    client: str
    started: float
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


def json_response(value: Any, status: HTTPStatus = HTTPStatus.OK, etag: str = "") -> Response:
    """`value` as JSON."""
    return Response(json.dumps(value, ensure_ascii=False).encode(), status, JSON_TYPE, etag)


def cacheable(body: bytes, content_type: str, level: int | None) -> Response:
    """A response revalidated by its hash: compressed at `level` if worth it (None: never)."""
    gz = gzip.compress(body, level, mtime=0) if level is not None and len(body) >= GZIP_MIN_BYTES else None
    return Response(body, content_type=content_type, etag=hashlib.blake2b(body, digest_size=12).hexdigest(), gz=gz)


def revalidated_json(request: Request, value: Any) -> Response:
    """`value` as JSON, revalidated by its hash and compressed if the client accepts it."""
    level = GZIP_LEVEL_ON_THE_FLY if "gzip" in request.headers.get("Accept-Encoding", "") else None
    response = cacheable(json.dumps(value, ensure_ascii=False).encode(), JSON_TYPE, level)
    response.headers.update(REVALIDATED)
    return response


Handler = Callable[[Request], Response]


@dataclass(frozen=True)
class Route:
    """`method` and `pattern` (whole path; groups become `Request.params`) served by `handler`.

    `scope`: the token scope required, None for a public route.
    """

    method: str
    pattern: str
    handler: Handler
    scope: str | None = None

    def match(self, path: str) -> tuple[str, ...] | None:
        """The path groups if this route serves `path`."""
        found = re.fullmatch(self.pattern, path)
        return found.groups() if found else None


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


def networks(specs: Iterable[str]) -> tuple[Network, ...]:
    """Parses `--allow-from` values (`100.64.0.0/10`, `127.0.0.1`)."""
    return tuple(ipaddress.ip_network(spec, strict=False) for spec in specs)


IDLE_TIMEOUT_S = 120.0  # an idle keep-alive connection is closed: one thread per connection


def make_handler(
    name: str, routes: list[Route], access: Access, log: Callable[[str], None] | None = None
) -> type[BaseHTTPRequestHandler]:
    """A request handler class serving `routes` under `access`. `log`: receives refusals (never a token)."""
    methods = {route.method for route in routes}

    def note(message: str) -> None:
        if log is not None:
            log(f"{name}: {message}")

    class ServiceHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = f"dcipher-{name}"
        timeout = IDLE_TIMEOUT_S
        # TCP_NODELAY: a response is written in one piece (`_send`); Nagle would only hold back its last segment until
        # the client acknowledges the others.
        disable_nagle_algorithm = True
        _headers_buffer: list[bytes]  # filled by send_header (http.server), written by flush_headers

        def log_message(self, *_: Any) -> None:
            return

        def _send(self, request: Request | None, response: Response) -> None:
            headers = {"X-Content-Type-Options": "nosniff", **response.headers}
            body = response.body
            etag = response.etag
            status = response.status
            if response.gz is not None and "gzip" in (request.headers.get("Accept-Encoding", "") if request else ""):
                body, etag = response.gz, f"{etag}-gz"
                headers["Content-Encoding"] = "gzip"
            elif response.gz is not None and not body:
                body = gzip.decompress(response.gz)
            if response.gz is not None:
                headers["Vary"] = "Accept-Encoding"
            if etag:
                headers["ETag"] = f'"{etag}"'
                if request is not None and status == HTTPStatus.OK and etag in request.if_none_match():
                    status, body = HTTPStatus.NOT_MODIFIED, b""
            # After an unread body the connection cannot be reused.
            if request is None or (not request.body_read and request.method in ("PUT", "POST")):
                headers["Connection"] = "close"  # also sets close_connection
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            if status != HTTPStatus.NOT_MODIFIED and (body or self.command != "HEAD"):
                self.send_header("Content-Type", response.content_type)
            self.send_header("Content-Length", str(len(body)))
            payload = b"" if self.command == "HEAD" else body
            if self.request_version == "HTTP/0.9":  # no headers at all: http.server keeps none
                self.wfile.write(payload)
                return
            # Headers and body in a single write: written apart, the body waits for the client to acknowledge the
            # headers, up to its delayed-ack timer.
            self._headers_buffer.append(b"\r\n" + payload)
            self.flush_headers()

        def _refuse(self, request: Request | None, status: HTTPStatus, message: str) -> None:
            self._send(request, json_response({"error": message}, status))

        def _handle(self) -> None:
            started = time.time()
            client = self.client_address[0]
            if not access.client_allowed(client):
                note(f"client {client} refused")
                self._refuse(None, HTTPStatus.FORBIDDEN, "client refused")
                return
            host = self.headers.get("Host", "")
            if not access.host_allowed(host):
                note(f"host {host[:64]!r} refused from {client}")  # sent by the client: quoted and cut
                self._refuse(None, HTTPStatus.FORBIDDEN, "host refused")
                return
            if self.command not in methods:
                allowed = ", ".join(sorted(methods))
                refusal = json_response({"error": "method not allowed"}, HTTPStatus.METHOD_NOT_ALLOWED)
                refusal.headers["Allow"] = allowed
                self._send(None, refusal)
                return
            url = urlsplit(self.path)
            matching = [(route, params) for route in routes if (params := route.match(url.path)) is not None]
            request = Request(
                self.command,
                url.path,
                (),
                parse_qs(url.query),
                self.headers,
                client,
                started,
                cast(BinaryIO, self.rfile),
            )
            if not matching:
                self._refuse(request, HTTPStatus.NOT_FOUND, "not found")
                return
            found = next(((route, params) for route, params in matching if route.method == self.command), None)
            if found is None:
                refusal = json_response({"error": "method not allowed"}, HTTPStatus.METHOD_NOT_ALLOWED)
                refusal.headers["Allow"] = ", ".join(sorted({route.method for route, _ in matching}))
                self._send(request, refusal)
                return
            route, request.params = found
            if route.scope is not None and route.scope not in access.scopes(self.headers.get("Authorization", "")):
                note(f"token refused from {client} on {self.command} {url.path}")
                self._refuse(request, HTTPStatus.UNAUTHORIZED, "token refused")
                return
            try:
                response = route.handler(request)
            except HttpError as exc:
                self._refuse(request, exc.status, exc.message)
                return
            except Disconnected:
                self.close_connection = True
                return
            try:
                self._send(request, response)
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True

        do_GET = do_HEAD = do_PUT = do_POST = do_DELETE = _handle

    return ServiceHandler
