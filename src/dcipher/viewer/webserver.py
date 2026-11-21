"""The dashboard HTTP server: interface files, JSON API, live view (SSE), response cache. Read-only.

Routes and access control come from `core/web.py`. The live view follows the SQLite database written by
`dcipher record` or by the reception service (committed every second).
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from http import HTTPStatus
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, BinaryIO

from .. import build_id
from ..core.web import (
    JSON_TYPE,
    Access,
    HttpError,
    Network,
    Request,
    Response,
    Route,
    cacheable,
    make_handler,
)
from .boardstatus import read_status, summarize
from .measures import MEASURES, RATE_SIGNAL
from .sessions import SessionStore, query_number
from .timeseries import CounterRate

STATIC_DIR = Path(__file__).resolve().parent / "web"


# Embedded fonts (Barlow, OFL licence: Barlow.LICENSE): no network in the car.
FONTS = ("barlow-400", "barlow-500", "barlow-600", "barlow-semi-condensed-500", "barlow-semi-condensed-600")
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
    **{f"/{name}.woff2": (f"{name}.woff2", "font/woff2") for name in FONTS},
}


LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


MAX_CACHED_RESPONSE_BYTES = 128_000_000


GZIP_LEVEL_STORED = 6  # compressed only once, then served again


GZIP_LEVEL_ON_THE_FLY = 1  # recomputed on each request


LIVE_KEEPALIVE_S = 5.0


# Always revalidated by the browser (ETag); the compressed form depends on Accept-Encoding.
REVALIDATED = {"Cache-Control": "no-cache", "Vary": "Accept-Encoding"}


def response_size(response: Response) -> int:
    """Bytes held by a cached response: body and compressed body."""
    return len(response.body) + len(response.gz or b"")


class ResponseCache:
    """Responses already computed, the least recently served removed first.

    A finished trip no longer changes: recomputing it on each opening cost 300 ms on the NAS. Keys contain the file
    version and the statuses, so a recomputed trip (`redecode --overwrite`) or a lifted badge never finds its old
    response there.
    """

    def __init__(self, max_bytes: int = MAX_CACHED_RESPONSE_BYTES) -> None:
        self.max_bytes = max_bytes
        self.size = 0
        self._entries: OrderedDict[tuple[Any, ...], Response] = OrderedDict()
        self._lock = threading.Lock()

    def fetch(self, key: tuple[Any, ...], compute: Callable[[], bytes], content_type: str = JSON_TYPE) -> Response:
        """The response stored under `key`, computed by `compute` if missing."""
        with self._lock:
            found = self._entries.get(key)
            if found is not None:
                self._entries.move_to_end(key)
                return found
        # Outside the lock: other requests do not wait for it.
        response = cacheable(compute(), content_type, GZIP_LEVEL_STORED)
        response.headers.update(REVALIDATED)
        with self._lock:
            previous = self._entries.pop(key, None)
            self.size -= response_size(previous) if previous else 0
            self._entries[key] = response
            self.size += response_size(response)
            while self.size > self.max_bytes:
                _, oldest = self._entries.popitem(last=False)
                self.size -= response_size(oldest)
        return response


def _json(request: Request, value: Any) -> Response:
    """`value` as JSON, revalidated by its hash and compressed if the client accepts it."""
    level = GZIP_LEVEL_ON_THE_FLY if "gzip" in request.headers.get("Accept-Encoding", "") else None
    response = cacheable(json.dumps(value, ensure_ascii=False).encode(), JSON_TYPE, level)
    response.headers.update(REVALIDATED)
    return response


class Dashboard:
    """The dashboard routes, over one sessions folder."""

    def __init__(self, store: SessionStore, board_status: Path | None = None, poll: float = 0.5) -> None:
        self.store = store
        self.board_status = board_status
        self.poll = poll
        self.responses = ResponseCache()

    def routes(self) -> list[Route]:
        """Every route: interface files, then the API."""
        static = [Route("GET", re.escape(path), self.static) for path in STATIC_FILES]
        board = [Route("GET", "/api/board", self.board)] if self.board_status is not None else []
        return [
            *static,
            Route("GET", "/api/health", lambda r: _json(r, {"ok": True, "build": build_id()})),
            Route("GET", "/api/sessions", self.sessions),
            Route("GET", "/api/overall", self.overall),
            *board,
            Route("GET", r"/api/session/([^/]+)/(data|stats|events|counts)", self.session),
            Route("GET", r"/api/session/([^/]+)/live", self.live),
        ]

    def static(self, request: Request) -> Response:
        """GET of an interface file."""
        name, content_type = STATIC_FILES[request.path]
        path = STATIC_DIR / name
        stat = path.stat()
        return self.responses.fetch(("static", name, stat.st_mtime_ns, stat.st_size), path.read_bytes, content_type)

    def sessions(self, request: Request) -> Response:
        """GET /api/sessions: every trip, definitions version and measures."""
        defs = self.store.defs
        value = {"sessions": self.store.list_sessions(), "defs_version": defs.version if defs else None}
        return _json(request, {**value, "measures": MEASURES})

    def overall(self, request: Request) -> Response:
        """GET /api/overall: All trips totals."""
        trips = self.store.finished_trips()
        return self._session_json(request, trips, ("overall",), lambda: self.store.overall(trips))

    def board(self, request: Request) -> Response:
        """GET /api/board: the board's state."""
        assert self.board_status is not None
        return _json(request, summarize(read_status(self.board_status), time.time()))

    def _find(self, session_id: str) -> dict[str, Any]:
        info = self.store.find(session_id)
        if info is None:
            raise HttpError(HTTPStatus.NOT_FOUND, "unknown session")
        return info

    def session(self, request: Request) -> Response:
        """GET /api/session/id/(data|stats|events|counts): one trip."""
        session_id, action = request.params
        info = self._find(session_id)
        store = self.store
        if action == "data":
            return self._session_json(request, (info,), ("data",), lambda: store.session_data(info))
        if action == "stats":
            scope = store.range_of(info, request.query)
            return self._session_json(request, (info,), ("stats", scope), lambda: store.session_stats(info, *scope))
        if action == "events":
            return self._session_json(request, (info,), ("events",), lambda: store.session_events(info))
        return self._session_json(request, (info,), ("counts",), lambda: store.session_counts(info))

    def _session_json(
        self, request: Request, infos: tuple[dict[str, Any], ...], key: tuple[Any, ...], compute: Callable[[], Any]
    ) -> Response:
        """A response over trips; computed only once if none of them is still being recorded."""
        if any(info["live"] for info in infos):
            return _json(request, compute())
        versions = tuple((info["file"], info["stamp"]) for info in infos)
        # A status can depend on the other sessions (`unseen` lifted): part of the key too.
        statuses = tuple(sorted(self.store.statuses().items()))
        return self.responses.fetch(
            (*key, *versions, statuses), lambda: json.dumps(compute(), ensure_ascii=False).encode()
        )

    def live(self, request: Request) -> Response:
        """Live view (Server-Sent Events): the new rows, until the end of the session."""
        info = self._find(request.params[0])
        after = int(query_number(request.query, "after", 0))

        def send(out: BinaryIO) -> None:
            self._stream(info, after, out)

        headers = {"Cache-Control": "no-store"}
        return Response(content_type="text/event-stream; charset=utf-8", headers=headers, stream=send)

    def _stream(self, info: dict[str, Any], after: int, out: BinaryIO) -> None:
        t0 = info["t0"] or 0.0
        rate = CounterRate()
        keepalive = time.monotonic()
        while True:
            rows, ended = self.store.tail(info, after)
            if rows:
                after = rows[-1][0]
                samples = [[round(ts - t0, 3), name, round(value, 4)] for _, ts, name, value in rows]
                for _, ts, name, value in rows:
                    if name == "fuel_counter":
                        samples += [[round(t - t0, 3), RATE_SIGNAL, round(v, 4)] for t, v in rate.feed(ts, value)]
                out.write(f"data: {json.dumps({'rowid': after, 'samples': samples})}\n\n".encode())
                out.flush()
                keepalive = time.monotonic()
            elif ended:
                out.write(b"event: ended\ndata: {}\n\n")
                out.flush()
                return
            elif time.monotonic() - keepalive > LIVE_KEEPALIVE_S:
                out.write(b": keepalive\n\n")
                out.flush()
                keepalive = time.monotonic()
            time.sleep(self.poll)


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
    handler = make_handler("dash", Dashboard(store, board_status).routes(), access, _log)
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


def _log(message: str) -> None:
    print(message, flush=True)
