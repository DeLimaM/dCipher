"""The dashboard HTTP server: interface files, JSON API, response cache. Read-only.

Routes and access control come from `web/http/`.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from http import HTTPStatus
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .. import build_id
from ..application.board.show_board_status import ShowBoardStatus
from ..infrastructure.board.device_status_file import DeviceStatusFile
from ..web.dashboard.board.board_controller import BoardController
from ..web.dashboard.board.board_presenter import BoardPresenter
from ..web.http.access import Access, Network
from ..web.http.http_error import HttpError
from ..web.http.request import Request
from ..web.http.response import Response
from ..web.http.response_cache import ResponseCache
from ..web.http.route import Route
from ..web.http.service_handler import ServiceHandler
from .answers import TripAnswers
from .measures import MEASURES
from .sessions import SessionStore

STATIC_DIR = Path(__file__).resolve().parent / "web"


# Embedded fonts (B612; OFL licence: B612.LICENSE): no network in the car.
FONTS = ("b612-400", "b612-700")
SCRIPTS = (
    "theme",
    "base",
    "plot",
    "cluster",
    "gauges",
    "dash",
    "stats",
    "diagnostics",
    "trips",
    "view",
    "pointer",
    "app",
    "board",
)
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    **{f"/{name}.js": (f"{name}.js", "text/javascript; charset=utf-8") for name in SCRIPTS},
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/logo.svg": ("logo.svg", "image/svg+xml"),
    **{f"/{name}.woff2": (f"{name}.woff2", "font/woff2") for name in FONTS},
}


LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


GZIP_LEVEL_STORED = 6  # compressed only once, then served again


class Dashboard:
    """The dashboard routes, over one sessions folder."""

    def __init__(self, store: SessionStore, board_status: Path | None = None) -> None:
        self.store = store
        self.answers = TripAnswers(store)
        self.board: BoardController | None = None
        if board_status is not None:
            self.board = BoardController(ShowBoardStatus(DeviceStatusFile(board_status)), BoardPresenter())
        self.responses = ResponseCache()

    def routes(self) -> list[Route]:
        """Every route: interface files, then the API."""
        static = [Route("GET", re.escape(path), self.static) for path in STATIC_FILES]
        board = [Route("GET", "/api/board", self.board.get)] if self.board is not None else []
        return [
            *static,
            Route("GET", "/api/health", lambda r: Response.revalidated_json(r, {"ok": True, "build": build_id()})),
            Route("GET", "/api/sessions", self.sessions),
            Route("GET", "/api/overall", self.overall),
            *board,
            Route("GET", r"/api/session/([^/]+)/(data|stats|events)", self.session),
        ]

    def static(self, request: Request) -> Response:
        """GET of an interface file."""
        name, content_type = STATIC_FILES[request.path]
        path = STATIC_DIR / name
        stat = path.stat()
        return self.responses.fetch(
            ("static", name, stat.st_mtime_ns, stat.st_size),
            lambda: Response.hashed(path.read_bytes(), content_type, GZIP_LEVEL_STORED),
        )

    def sessions(self, request: Request) -> Response:
        """GET /api/sessions: every trip, definitions version and measures."""
        defs = self.store.defs
        value = {"sessions": self.store.list_sessions(), "defs_version": defs.version if defs else None}
        return Response.revalidated_json(request, {**value, "measures": MEASURES})

    def overall(self, _: Request) -> Response:
        """GET /api/overall: All trips totals."""
        trips = self.store.finished_trips()
        return self._of_trips(trips, ("overall",), lambda: self.answers.respond(self.store.overall(trips)))

    def _find(self, session_id: str) -> dict[str, Any]:
        info = self.store.find(session_id)
        if info is None:
            raise HttpError(HTTPStatus.NOT_FOUND, "unknown session")
        return info

    def session(self, request: Request) -> Response:
        """GET /api/session/id/(data|stats|events): one trip."""
        session_id, action = request.params
        info = self._find(session_id)
        if action == "stats" and ("from" in request.query or "to" in request.query):
            scope = self.store.range_of(info, request.query)
            return self._of_trips(
                (info,), ("stats", scope), lambda: self.answers.respond(self.store.session_stats(info, *scope))
            )
        return self._of_trips((info,), (action,), lambda: self.answers.get(info, action))

    def _of_trips(
        self, infos: tuple[dict[str, Any], ...], key: tuple[Any, ...], compute: Callable[[], Response]
    ) -> Response:
        """A response over trips, computed once per version of these trips."""
        versions = tuple((info["file"], info["stamp"]) for info in infos)
        # A status can depend on the other sessions (`unseen` lifted): part of the key too.
        statuses = tuple(sorted(self.store.statuses().items()))
        return self.responses.fetch((*key, *versions, statuses), compute)


def make_server(
    store: SessionStore,
    host: str = "127.0.0.1",
    port: int = 8765,
    extra_hosts: tuple[str, ...] = (),
    board_status: Path | None = None,
    allow_from: tuple[Network, ...] = (),
) -> ThreadingHTTPServer:
    """The dashboard on `host:port`.

    `Host` header filter: local names when listening locally, plus `extra_hosts`; on another address, only if names
    are given. `allow_from`: client networks accepted (empty: all).
    """
    allowed = set(LOCAL_HOSTS) if host in LOCAL_HOSTS else set()
    if extra_hosts:
        allowed |= {host, *extra_hosts}
    access = Access(networks=allow_from, hosts=frozenset(allowed))
    handler = ServiceHandler.serving("dash", Dashboard(store, board_status).routes(), access, _log)
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


def _log(message: str) -> None:
    print(message, flush=True)
