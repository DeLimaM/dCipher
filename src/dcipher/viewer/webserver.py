"""The dashboard HTTP server: interface files, JSON API, live view (SSE), response cache.

The live view follows the SQLite database written by `dcipher record` (WAL, committed every second).
"""

from __future__ import annotations

import gzip
import hashlib
import json
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .. import build_id
from .analysis import (
    CounterRate,
)
from .boardstatus import read_status, summarize
from .measures import (
    MEASURES,
    RATE_SIGNAL,
)
from .sessions import (
    SessionStore,
    query_number,
)

STATIC_DIR = Path(__file__).resolve().parent / "web"


# Embedded fonts (Barlow, OFL licence: Barlow.LICENSE): no network in the car.
FONTS = ("barlow-400", "barlow-500", "barlow-600", "barlow-semi-condensed-500", "barlow-semi-condensed-600")
SCRIPTS = ("theme", "base", "plot", "dash", "stats", "diagnostics", "trips", "view", "app", "board")
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    **{f"/{name}.js": (f"{name}.js", "text/javascript; charset=utf-8") for name in SCRIPTS},
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    **{f"/{name}.woff2": (f"{name}.woff2", "font/woff2") for name in FONTS},
}


LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


MAX_CACHED_RESPONSE_BYTES = 128_000_000


GZIP_MIN_BYTES = 1024


GZIP_LEVEL_STORED = 6  # compressed only once, then served again


GZIP_LEVEL_ON_THE_FLY = 1  # recomputed on each request


JSON_TYPE = "application/json; charset=utf-8"


@dataclass(frozen=True)
class Payload:
    """A response ready to send: the body, its compressed version if worthwhile, its hash."""

    body: bytes
    gz: bytes | None
    etag: str

    @property
    def size(self) -> int:
        return len(self.body) + len(self.gz or b"")


def make_payload(body: bytes, level: int | None) -> Payload:
    gz = gzip.compress(body, level, mtime=0) if level is not None and len(body) >= GZIP_MIN_BYTES else None
    return Payload(body, gz, hashlib.blake2b(body, digest_size=12).hexdigest())


class ResponseCache:
    """Responses already computed, the least recently served removed first.

    A finished trip no longer changes: recomputing it on each opening cost 300 ms on the NAS. Keys contain the file
    version and the statuses, so a recomputed trip (`redecode --overwrite`) or a lifted badge never finds its old
    response there.
    """

    def __init__(self, max_bytes: int = MAX_CACHED_RESPONSE_BYTES) -> None:
        self.max_bytes = max_bytes
        self.size = 0
        self._entries: OrderedDict[tuple[Any, ...], Payload] = OrderedDict()
        self._lock = threading.Lock()

    def fetch(self, key: tuple[Any, ...], compute: Callable[[], bytes]) -> Payload:
        with self._lock:
            found = self._entries.get(key)
            if found is not None:
                self._entries.move_to_end(key)
                return found
        payload = make_payload(compute(), GZIP_LEVEL_STORED)  # outside the lock: other requests do not wait for it
        with self._lock:
            previous = self._entries.pop(key, None)
            self.size -= previous.size if previous else 0
            self._entries[key] = payload
            self.size += payload.size
            while self.size > self.max_bytes:
                _, oldest = self._entries.popitem(last=False)
                self.size -= oldest.size
        return payload


def make_handler(
    store: SessionStore,
    allowed_hosts: set[str],
    poll: float = 0.5,
    board_status: Path | None = None,
) -> type[BaseHTTPRequestHandler]:
    responses = ResponseCache()

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "ecu-dash"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _accepts_gzip(self) -> bool:
            return "gzip" in self.headers.get("Accept-Encoding", "")

        def _deliver(self, status: HTTPStatus, payload: Payload, content_type: str) -> None:
            """Sends the response, or 304 if the browser already has this version (always revalidated)."""
            compressed = payload.gz is not None and self._accepts_gzip()
            etag = f'"{payload.etag}-gz"' if compressed else f'"{payload.etag}"'
            unchanged = status == HTTPStatus.OK and etag in self.headers.get("If-None-Match", "")
            body = (payload.gz if compressed else payload.body) or b""
            self.send_response(HTTPStatus.NOT_MODIFIED if unchanged else status)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Vary", "Accept-Encoding")
            self.send_header("X-Content-Type-Options", "nosniff")
            if not unchanged:
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                if compressed:
                    self.send_header("Content-Encoding", "gzip")
            self.end_headers()
            if not unchanged:
                self.wfile.write(body)

        def _json(self, value: Any, status: HTTPStatus = HTTPStatus.OK) -> None:
            level = GZIP_LEVEL_ON_THE_FLY if self._accepts_gzip() else None
            self._deliver(status, make_payload(json.dumps(value, ensure_ascii=False).encode(), level), JSON_TYPE)

        def _session_json(
            self, infos: tuple[dict[str, Any], ...], key: tuple[Any, ...], compute: Callable[[], Any]
        ) -> None:
            """Computes a response over trips; only once if none of them is still being recorded."""
            if any(info["live"] for info in infos):
                self._json(compute())
                return
            versions = tuple((info["file"], info["stamp"]) for info in infos)
            # A status can depend on the other sessions (`unseen` lifted): part of the key too.
            statuses = tuple(sorted(store.statuses().items()))
            payload = responses.fetch(
                (*key, *versions, statuses), lambda: json.dumps(compute(), ensure_ascii=False).encode()
            )
            self._deliver(HTTPStatus.OK, payload, JSON_TYPE)

        def _host_allowed(self) -> bool:
            host = self.headers.get("Host", "")
            name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
            return not allowed_hosts or name in allowed_hosts

        def do_GET(self) -> None:
            if not self._host_allowed():
                self._json({"error": "host refused"}, HTTPStatus.FORBIDDEN)
                return
            url = urlsplit(self.path)
            query = parse_qs(url.query)
            if url.path in STATIC_FILES:
                name, content_type = STATIC_FILES[url.path]
                path = STATIC_DIR / name
                stat = path.stat()
                payload = responses.fetch(("static", name, stat.st_mtime_ns, stat.st_size), path.read_bytes)
                self._deliver(HTTPStatus.OK, payload, content_type)
            elif url.path == "/api/health":
                self._json({"ok": True, "build": build_id()})
            elif url.path == "/api/sessions":
                self._json(
                    {
                        "sessions": store.list_sessions(),
                        "defs_version": store.defs.version if store.defs else None,
                        "measures": MEASURES,
                    }
                )
            elif url.path == "/api/overall":
                trips = store.finished_trips()
                self._session_json(trips, ("overall",), lambda: store.overall(trips))
            elif url.path == "/api/board" and board_status is not None:
                self._json(summarize(read_status(board_status), time.time()))
            elif match := re.fullmatch(r"/api/session/([^/]+)/(data|stats|events|counts|live)", url.path):
                self._session(match.group(1), match.group(2), query)
            else:
                self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            self.close_connection = True  # any body has not been read
            self._json({"error": "read-only"}, HTTPStatus.METHOD_NOT_ALLOWED)

        do_DELETE = do_POST

        def _session(self, session_id: str, action: str, query: dict[str, list[str]]) -> None:
            info = store.find(session_id)
            if info is None:
                self._json({"error": "unknown session"}, HTTPStatus.NOT_FOUND)
            elif action == "data":
                self._session_json((info,), ("data",), lambda: store.session_data(info))
            elif action == "stats":
                scope = store.range_of(info, query)
                self._session_json((info,), ("stats", scope), lambda: store.session_stats(info, *scope))
            elif action == "events":
                self._session_json((info,), ("events",), lambda: store.session_events(info))
            elif action == "counts":
                self._session_json((info,), ("counts",), lambda: store.session_counts(info))
            else:
                self._stream(info, int(query_number(query, "after", 0)))

        def _stream(self, info: dict[str, Any], after: int) -> None:
            """Live view (Server-Sent Events): the new rows, until the end of the session."""
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            t0 = info["t0"] or 0.0
            rate = CounterRate()
            keepalive = time.monotonic()
            try:
                while True:
                    rows, ended = store.tail(info, after)
                    if rows:
                        after = rows[-1][0]
                        samples = [[round(ts - t0, 3), name, round(value, 4)] for _, ts, name, value in rows]
                        for _, ts, name, value in rows:
                            if name == "fuel_counter":
                                samples += [
                                    [round(t - t0, 3), RATE_SIGNAL, round(v, 4)] for t, v in rate.feed(ts, value)
                                ]
                        self.wfile.write(f"data: {json.dumps({'rowid': after, 'samples': samples})}\n\n".encode())
                        self.wfile.flush()
                        keepalive = time.monotonic()
                    elif ended:
                        self.wfile.write(b"event: ended\ndata: {}\n\n")
                        self.wfile.flush()
                        return
                    elif time.monotonic() - keepalive > 5.0:
                        self.wfile.write(b": toujours la\n\n")
                        self.wfile.flush()
                        keepalive = time.monotonic()
                    time.sleep(poll)
            except (BrokenPipeError, ConnectionResetError):
                return

    return Handler


def make_server(
    store: SessionStore,
    host: str = "127.0.0.1",
    port: int = 8765,
    extra_hosts: tuple[str, ...] = (),
    board_status: Path | None = None,
) -> ThreadingHTTPServer:
    # On another address, the filter only applies if names are given (`--allowed-host`).
    allowed = set(LOCAL_HOSTS) if host in LOCAL_HOSTS else set()
    if extra_hosts:
        allowed |= {host, *extra_hosts}
    server = ThreadingHTTPServer((host, port), make_handler(store, allowed, board_status=board_status))
    server.daemon_threads = True
    return server
