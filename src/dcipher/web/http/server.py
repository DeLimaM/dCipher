"""The HTTP server shared by the two services."""

import gzip
import time
from collections.abc import Callable, Iterable, Sequence
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, BinaryIO, cast
from urllib.parse import parse_qs, urlsplit

from .messages import Access, Disconnected, HttpError, Request, Response, Route


class Router:
    """Finds the route that serves a request."""

    def __init__(self, routes: Sequence[Route]) -> None:
        self._routes = routes
        self._methods = {route.method for route in routes}

    def check_method(self, method: str) -> None:
        """Refuses (405) a method that no route of the service has."""
        if method not in self._methods:
            raise self._method_refused(self._methods)

    def find(self, method: str, path: str) -> tuple[Route, tuple[str, ...]]:
        """The route and the groups of its path; 404 for an unknown path, 405 for a known one under this method."""
        matching = [(route, params) for route in self._routes if (params := route.match(path)) is not None]
        if not matching:
            raise HttpError(HTTPStatus.NOT_FOUND, "not found")
        for route, params in matching:
            if route.method == method:
                return route, params
        raise self._method_refused({route.method for route, _ in matching})

    @staticmethod
    def _method_refused(allowed: Iterable[str]) -> HttpError:
        return HttpError(HTTPStatus.METHOD_NOT_ALLOWED, "method not allowed", {"Allow": ", ".join(sorted(allowed))})


class ResponseWriter:
    """Writes responses: choice of the compressed body, entity tag, headers.

    `request` is None for a sender refused before its request is read: nothing of it is used, and the connection closes.
    """

    def write(self, handler: BaseHTTPRequestHandler, request: Request | None, response: Response) -> None:
        """Sends `response` on the connection of `handler`."""
        headers = {"X-Content-Type-Options": "nosniff", **response.headers}
        body, etag = self._representation(request, response, headers)
        status = response.status
        if etag:
            headers["ETag"] = f'"{etag}"'
            if request is not None and status == HTTPStatus.OK and etag in request.if_none_match():
                status, body = HTTPStatus.NOT_MODIFIED, b""
        # After an unread body the connection cannot be reused.
        if request is None or (not request.body_read and request.method in ("PUT", "POST")):
            headers["Connection"] = "close"  # also sets close_connection
        if status != HTTPStatus.NOT_MODIFIED and (body or handler.command != "HEAD"):
            headers["Content-Type"] = response.content_type
        headers["Content-Length"] = str(len(body))
        self._send(handler, status, headers, b"" if handler.command == "HEAD" else body)

    @staticmethod
    def _representation(request: Request | None, response: Response, headers: dict[str, str]) -> tuple[bytes, str]:
        """The body this client can read and its entity tag; completes `headers` accordingly."""
        if response.gz is None:
            return response.body, response.etag
        body, etag = response.body, response.etag
        if request is not None and request.accepts_gzip():
            headers["Content-Encoding"] = "gzip"
            body, etag = response.gz, f"{etag}-gz"
        headers["Vary"] = "Accept-Encoding"
        return body or gzip.decompress(response.gz), etag

    @staticmethod
    def _send(handler: BaseHTTPRequestHandler, status: HTTPStatus, headers: dict[str, str], payload: bytes) -> None:
        handler.send_response(status)
        for key, value in headers.items():
            handler.send_header(key, value)
        if handler.request_version == "HTTP/0.9":  # no headers at all: http.server keeps none
            handler.wfile.write(payload)
            return
        # Headers and body in a single write: written apart, the body waits for the client to acknowledge the headers,
        # up to its delayed-ack timer. `_headers_buffer`: filled by send_header, written by flush_headers.
        handler._headers_buffer.append(b"\r\n" + payload)  # type: ignore[attr-defined]
        handler.flush_headers()


IDLE_TIMEOUT_S = 120.0  # an idle keep-alive connection is closed: one thread per connection
LOGGED_HOST_LENGTH = 64


class ServiceHandler(BaseHTTPRequestHandler):
    """Answers the requests of one connection.

    It checks, in this order: the client address (`Access.networks`), the `Host` header (`Access.hosts`, against DNS
    rebinding), the method, the route, then the token and its scope (`Access.tokens`). `log` receives the refusals,
    never a token.
    """

    protocol_version = "HTTP/1.1"
    timeout = IDLE_TIMEOUT_S
    # TCP_NODELAY: a response is written in one piece (`ResponseWriter`); Nagle would only hold back its last segment
    # until the client acknowledges the others.
    disable_nagle_algorithm = True

    def __init__(
        self, name: str, router: Router, access: Access, log: Callable[[str], None] | None, *connection: Any
    ) -> None:
        self._name = name
        self._router = router
        self._access = access
        self._log = log
        self._writer = ResponseWriter()
        self.server_version = f"dcipher-{name}"
        super().__init__(*connection)  # serves the whole connection

    @classmethod
    def serving(
        cls, name: str, routes: list[Route], access: Access, log: Callable[[str], None] | None = None
    ) -> Callable[..., "ServiceHandler"]:
        """What an HTTP server calls for each connection, to serve `routes` under `access`."""
        router = Router(routes)

        def serve(*connection: Any) -> ServiceHandler:
            return cls(name, router, access, log, *connection)

        return serve

    def log_message(self, *_: Any) -> None:
        """No line per request: only refusals are logged."""

    def _note(self, message: str) -> None:
        if self._log is not None:
            self._log(f"{self._name}: {message}")

    def _handle(self) -> None:
        started = time.time()
        try:
            self._check_sender()
        except HttpError as refusal:
            self._writer.write(self, None, self._refused(refusal))
            return
        request = self._request(started)
        try:
            response = self._answer(request)
        except HttpError as refusal:
            response = self._refused(refusal)
        except Disconnected:
            self.close_connection = True
            return
        try:
            self._writer.write(self, request, response)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    do_GET = do_HEAD = do_PUT = do_POST = do_DELETE = _handle

    def _check_sender(self) -> None:
        """Refuses what does not depend on the path: the client, the name it asks for, the method."""
        client = self.client_address[0]
        if not self._access.client_allowed(client):
            self._note(f"client {client} refused")
            raise HttpError(HTTPStatus.FORBIDDEN, "client refused")
        host = self.headers.get("Host", "")
        if not self._access.host_allowed(host):
            self._note(f"host {host[:LOGGED_HOST_LENGTH]!r} refused from {client}")  # sent by the client: quoted, cut
            raise HttpError(HTTPStatus.FORBIDDEN, "host refused")
        self._router.check_method(self.command)

    def _request(self, started: float) -> Request:
        url = urlsplit(self.path)
        return Request(
            method=self.command,
            path=url.path,
            params=(),
            query=parse_qs(url.query),
            headers=self.headers,
            client=self.client_address[0],
            started=started,
            stream=cast(BinaryIO, self.rfile),
        )

    def _answer(self, request: Request) -> Response:
        route, request.params = self._router.find(request.method, request.path)
        granted = self._access.scopes(request.headers.get("Authorization", ""))
        if route.scope is not None and route.scope not in granted:
            self._note(f"token refused from {request.client} on {request.method} {request.path}")
            raise HttpError(HTTPStatus.UNAUTHORIZED, "token refused")
        return route.handler(request)

    @staticmethod
    def _refused(refusal: HttpError) -> Response:
        response = Response.json({"error": refusal.message}, refusal.status)
        response.headers.update(refusal.headers)
        return response


class HttpService(ThreadingHTTPServer):
    """Serves `routes` under `access`, one thread per connection; `log` receives the refusals."""

    daemon_threads = True

    def __init__(
        self,
        name: str,
        address: tuple[str, int],
        routes: list[Route],
        access: Access,
        log: Callable[[str], None] | None,
    ) -> None:
        super().__init__(address, ServiceHandler.serving(name, routes, access, log))
