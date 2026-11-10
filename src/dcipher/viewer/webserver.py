"""Le serveur HTTP du tableau de bord : fichiers de l'interface, API JSON, direct (SSE), cache des réponses.

Le direct suit la base SQLite qu'écrit `dcipher record` (WAL, validée chaque seconde). La vidéo est optionnelle,
branché par `dcipher.cli` : ce module ne connaît que son interface (`videoapi`).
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

from .analysis import (
    CounterRate,
)
from .boardstatus import read_status, summarize
from .measures import (
    COCKPIT,
    MEASURES,
    PANELS,
    RATE_SIGNAL,
    TILES,
)
from .sessions import (
    SessionStore,
    query_number,
)
from .videoapi import VideoBackend, VideoBusy, VideoError

STATIC_DIR = Path(__file__).resolve().parent / "web"


STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/base.js": ("base.js", "text/javascript; charset=utf-8"),
    "/charts.js": ("charts.js", "text/javascript; charset=utf-8"),
    "/cockpit.js": ("cockpit.js", "text/javascript; charset=utf-8"),
    "/stats.js": ("stats.js", "text/javascript; charset=utf-8"),
    "/overall.js": ("overall.js", "text/javascript; charset=utf-8"),
    "/compare.js": ("compare.js", "text/javascript; charset=utf-8"),
    "/diagnostics.js": ("diagnostics.js", "text/javascript; charset=utf-8"),
    "/view.js": ("view.js", "text/javascript; charset=utf-8"),
    "/trips.js": ("trips.js", "text/javascript; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/uPlot.iife.min.js": ("uPlot.iife.min.js", "text/javascript; charset=utf-8"),
    "/uPlot.min.css": ("uPlot.min.css", "text/css; charset=utf-8"),
    "/video.js": ("video.js", "text/javascript; charset=utf-8"),
    "/board.js": ("board.js", "text/javascript; charset=utf-8"),
}


MAX_VIDEO_REQUEST_BYTES = 4096


VIDEO_CHUNK_BYTES = 1 << 20


LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


MAX_CACHED_RESPONSE_BYTES = 128_000_000


GZIP_MIN_BYTES = 1024


GZIP_LEVEL_STORED = 6  # compressé une seule fois, puis resservi


GZIP_LEVEL_ON_THE_FLY = 1  # recalculé à chaque requête


JSON_TYPE = "application/json; charset=utf-8"


@dataclass(frozen=True)
class Payload:
    """Une réponse prête à envoyer : le corps, sa version compressée s'il en vaut la peine, son empreinte."""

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
    """Réponses déjà calculées, les moins récemment servies retirées d'abord.

    Un trajet terminé ne change plus : le recalculer à chaque ouverture coûtait 300 ms sur le NAS. Les clés contiennent
    la version du fichier, un trajet recalculé (`redecode --overwrite`) n'y retrouve donc jamais son ancienne réponse.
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
        payload = make_payload(compute(), GZIP_LEVEL_STORED)  # hors du verrou : les autres requêtes ne l'attendent pas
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
    video: VideoBackend | None = None,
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
            """Envoie la réponse, ou 304 si le navigateur a déjà cette version (toujours revérifiée)."""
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
            """Calcule une réponse sur des trajets ; une seule fois si aucun n'est encore en cours d'enregistrement."""
            if any(info["live"] for info in infos):
                self._json(compute())
                return
            versions = tuple((info["file"], info["stamp"]) for info in infos)
            payload = responses.fetch((*key, *versions), lambda: json.dumps(compute(), ensure_ascii=False).encode())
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
            elif url.path == "/api/sessions":
                self._json(
                    {
                        "sessions": store.list_sessions(),
                        "defs_version": store.defs.version if store.defs else None,
                        "measures": MEASURES,
                        "panels": PANELS,
                        "cockpit": COCKPIT,
                        "tiles": TILES,
                        "video": video is not None,
                    }
                )
            elif url.path == "/api/compare":
                self._compare(query)
            elif url.path == "/api/overall":
                trips = store.finished_trips()
                self._session_json(trips, ("overall",), lambda: store.overall(trips))
            elif url.path == "/api/board" and board_status is not None:
                self._json(summarize(read_status(board_status), time.time()))
            elif match := re.fullmatch(r"/api/session/([^/]+)/(data|stats|events|live)", url.path):
                self._session(match.group(1), match.group(2), query)
            elif video is not None and (match := re.fullmatch(r"/api/video/([0-9a-f]{32})(/file)?", url.path)):
                if match.group(2):
                    self._video_file(video, match.group(1), "download" in query)
                else:
                    state = video.status(match.group(1))
                    self._json(state or {"error": "unknown video"}, HTTPStatus.OK if state else HTTPStatus.NOT_FOUND)
            else:
                self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)

        def _refuse(self, status: HTTPStatus, message: str) -> None:
            self.close_connection = True  # le corps éventuel n'a pas été lu
            self._json({"error": message}, status)

        def do_POST(self) -> None:
            if not self._host_allowed():
                self._refuse(HTTPStatus.FORBIDDEN, "host refused")
            elif video is None or urlsplit(self.path).path != "/api/video":
                self._refuse(HTTPStatus.NOT_FOUND, "not found")
            elif self.headers.get_content_type() != "application/json":  # un formulaire d'un autre site ne passe pas
                self._refuse(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "JSON expected")
            else:
                self._video_request(video)

        def _video_request(self, service: VideoBackend) -> None:
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                length = -1
            if not 0 <= length <= MAX_VIDEO_REQUEST_BYTES:
                self._refuse(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "invalid body length")
                return
            try:
                body = json.loads(self.rfile.read(length))
            except ValueError:
                self._json({"error": "invalid JSON"}, HTTPStatus.BAD_REQUEST)
                return
            info = store.find(body.get("session", "")) if isinstance(body, dict) else None
            if info is None:
                self._json({"error": "unknown session"}, HTTPStatus.NOT_FOUND)
                return
            try:
                self._json(service.request(info, body))
            except VideoError as exc:
                self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except VideoBusy as exc:
                self._json({"error": str(exc)}, HTTPStatus.TOO_MANY_REQUESTS)

        def do_DELETE(self) -> None:
            match = re.fullmatch(r"/api/video/([0-9a-f]{32})", urlsplit(self.path).path)
            if not self._host_allowed():
                self._refuse(HTTPStatus.FORBIDDEN, "host refused")
            elif video is None or match is None:
                self._refuse(HTTPStatus.NOT_FOUND, "not found")
            else:
                self._json({"cancelled": video.cancel(match.group(1))})

        def _video_file(self, service: VideoBackend, key: str, download: bool) -> None:
            path = service.path_of(key)
            if not path.is_file():
                self._json({"error": "video not available"}, HTTPStatus.NOT_FOUND)
                return
            size = path.stat().st_size
            first, last, status = 0, size - 1, HTTPStatus.OK
            if wanted := re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", "")):
                first = int(wanted.group(1))
                last = min(int(wanted.group(2)), last) if wanted.group(2) else last
                status = HTTPStatus.PARTIAL_CONTENT
                if first > last:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
            self.send_response(status)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(last - first + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("X-Content-Type-Options", "nosniff")
            if status == HTTPStatus.PARTIAL_CONTENT:
                self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
            if download:
                self.send_header("Content-Disposition", f'attachment; filename="{service.name_of(key)}"')
            self.end_headers()
            try:
                with path.open("rb") as source:
                    source.seek(first)
                    remaining = last - first + 1
                    while remaining and (chunk := source.read(min(remaining, VIDEO_CHUNK_BYTES))):
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):  # lecteur fermé, ou saut ailleurs dans la vidéo
                self.close_connection = True

        def _compare(self, query: dict[str, list[str]]) -> None:
            a = store.find(query.get("a", [""])[0])
            b = store.find(query.get("b", [""])[0])
            if a is None or b is None:
                self._json({"error": "unknown session"}, HTTPStatus.NOT_FOUND)
                return
            self._session_json((a, b), ("compare",), lambda: store.compare(a, b))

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
            else:
                self._stream(info, int(query_number(query, "after", 0)))

        def _stream(self, info: dict[str, Any], after: int) -> None:
            """Direct (Server-Sent Events) : les nouvelles lignes, jusqu'à la fin de la session."""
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
    video: VideoBackend | None = None,
    board_status: Path | None = None,
) -> ThreadingHTTPServer:
    # Sur une autre adresse, le filtre ne s'applique que si des noms sont donnés (`--allowed-host`).
    allowed = set(LOCAL_HOSTS) if host in LOCAL_HOSTS else set()
    if extra_hosts:
        allowed |= {host, *extra_hosts}
    server = ThreadingHTTPServer((host, port), make_handler(store, allowed, video=video, board_status=board_status))
    server.daemon_threads = True
    return server
