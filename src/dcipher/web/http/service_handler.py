"""The requests of a service, from the connection to its routes."""

import time
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler
from typing import Any, BinaryIO, cast
from urllib.parse import parse_qs, urlsplit

from .access import Access
from .disconnected import Disconnected
from .http_error import HttpError
from .request import Request
from .response import Response
from .response_writer import ResponseWriter
from .route import Route
from .router import Router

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
