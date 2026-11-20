"""Trip reception: the board's (`/api/trip`) and the laptop's session files (`/api/session-file`).

The whole-bus archive (WiCAN microSD) arrives separately, in chunks of raw sectors (`/api/archive`,
`core/archive.py`). Trips are drawn either from it or from the filtered captures (`TripStore.trips_from`).
The board comes here to fetch its list of read requests (`/api/poll`, `core/pollplan.py`) and its settings that may
change without flashing (`/api/config`, `core/boardconfig.py`: networks, hotspot, Tailscale, secrets included, so
only behind the token and never written to the logs).

For the board: keeps the received file, then produces `.log` and `.sqlite`. For the laptop (`sync.py`): copied as is,
written to disk as it arrives. Behind a token. Only this service writes to the trips folder; the dashboard only has
read access to it. No path to the bus: nobody gives it any command.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import shutil
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .. import build_id
from ..core.archive import CARD_ID, SECTOR_SIZE, ArchiveFormatError
from ..core.boardconfig import BoardConfigFile
from ..core.pollplan import PollPlanError, poll_plan, poll_plan_text
from ..core.tripfile import TripFormatError
from ..core.tripstore import (
    BAD_HASH,
    CONFLICT,
    CUT,
    READ_CHUNK,
    SESSION_FILE,
    SHA256_HEX,
    TripStore,
)

MAX_TRIP_BYTES = 32 * 1024 * 1024  # more than the board's log: beyond that, it is not a trip


MAX_STATUS_BYTES = 8192


MAX_ARCHIVE_BYTES = 256 * SECTOR_SIZE  # 1 MB: the board sends 64 sectors at a time


MAX_LIVE_CHUNK_BYTES = 64 * 1024  # much more than a catch-up in one go: the board sends in blocks of a few KB


MAX_SESSION_FILE_BYTES = 8 * 1024**3  # whole bus: ~205 MB/h, far more than a day of driving


SETTLE_TICK_SECONDS = 15.0


LIVE_FIELDS = ("boot", "session", "offset", "uptime_ms")


SESSION_FILE_PATH = re.compile(r"/api/session-file/([^/]+)")


def make_handler(store: TripStore, token: str, config: BoardConfigFile | None = None) -> type[BaseHTTPRequestHandler]:
    settings = config if config is not None else BoardConfigFile(None)
    try:
        plan: dict[str, Any] | None = poll_plan(store.defs)
        plan_error = ""
    except PollPlanError as exc:
        plan, plan_error = None, str(exc)
        print(f"ingest: liste d'interrogation refusée, la carte garde la sienne : {exc}", flush=True)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "ecu-ingest"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _json(self, value: dict[str, Any], status: HTTPStatus = HTTPStatus.OK, etag: str = "") -> None:
            body = json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            if etag:
                self.send_header("ETag", f'"{etag}"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _refuse(self, status: HTTPStatus, error: str) -> None:
            self.close_connection = True  # any body is not read: the connection cannot be reused
            self._json({"error": error}, status)

        def _authorized(self) -> bool:
            given = self.headers.get("Authorization", "")
            return hmac.compare_digest(given.encode(), f"Bearer {token}".encode())

        def _length(self, limit: int) -> int | None:
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self._refuse(HTTPStatus.LENGTH_REQUIRED, "taille requise")
                return None
            if not 0 < length <= limit:
                self._refuse(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "taille refusée")
                return None
            return length

        def _body(self, length: int) -> bytes | None:
            chunks, left = [], length
            while left:
                chunk = self.rfile.read(min(left, READ_CHUNK))
                if not chunk:
                    self.close_connection = True
                    return None
                chunks.append(chunk)
                left -= len(chunk)
            return b"".join(chunks)

        def _send_session_file(self, name: str) -> None:
            path = store.sessions / name
            if not SESSION_FILE.fullmatch(name):
                self._refuse(HTTPStatus.BAD_REQUEST, "nom refusé")
                return
            if not path.is_file():
                self._refuse(HTTPStatus.NOT_FOUND, "introuvable")
                return
            with path.open("rb") as fh:
                info = os.fstat(fh.fileno())
                digest = hashlib.file_digest(fh, "sha256").hexdigest()
                fh.seek(0)
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(info.st_size))
                self.send_header("X-Content-SHA256", digest)
                self.send_header("X-Mtime-Ns", str(info.st_mtime_ns))
                self.end_headers()
                try:
                    shutil.copyfileobj(fh, self.wfile, READ_CHUNK)
                except (BrokenPipeError, ConnectionResetError):
                    self.close_connection = True  # the laptop disconnected: it will try again

        def do_HEAD(self) -> None:
            # The laptop asks whether a session file extends its copy (trip completed after it pulled it):
            # 200 if the first `prefix_size` bytes have the hash `prefix_sha256`, 409 otherwise. Never a body.
            url = urlsplit(self.path)
            file_match = SESSION_FILE_PATH.fullmatch(url.path)
            if file_match is None:
                status = HTTPStatus.NOT_FOUND
            elif not self._authorized():
                status = HTTPStatus.UNAUTHORIZED
            else:
                status = self._prefix_status(file_match.group(1), parse_qs(url.query))
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _prefix_status(self, name: str, query: dict[str, list[str]]) -> HTTPStatus:
            sha = query.get("prefix_sha256", [""])[0]
            try:
                size = int(query.get("prefix_size", [""])[0])
            except ValueError:
                return HTTPStatus.BAD_REQUEST
            if not SESSION_FILE.fullmatch(name) or not SHA256_HEX.match(sha) or size < 0:
                return HTTPStatus.BAD_REQUEST
            path = store.sessions / name
            if not path.is_file():
                return HTTPStatus.NOT_FOUND
            digest, left = hashlib.sha256(), size
            with path.open("rb") as fh:
                while left and (chunk := fh.read(min(READ_CHUNK, left))):
                    digest.update(chunk)
                    left -= len(chunk)
            return HTTPStatus.OK if not left and digest.hexdigest() == sha else HTTPStatus.CONFLICT

        def do_GET(self) -> None:
            path = urlsplit(self.path).path
            if path == "/api/health":
                # The board's clock comes from here; the laptop takes the vehicle counter calibration from it.
                self._json(
                    {
                        "ok": True,
                        "build": build_id(),
                        "now_ms": int(time.time() * 1000),
                        "clock_offset_s": store.clock_offset(),
                    }
                )
                return
            file_match = SESSION_FILE_PATH.fullmatch(path)
            if path not in ("/api/sessions", "/api/trip-status", "/api/poll", "/api/config") and file_match is None:
                self._refuse(HTTPStatus.NOT_FOUND, "introuvable")
            elif not self._authorized():
                self._refuse(HTTPStatus.UNAUTHORIZED, "jeton refusé")
            elif path == "/api/config":
                self._send_config(parse_qs(urlsplit(self.path).query).get("format", [""])[0])
            elif path == "/api/poll":
                self._send_poll_plan(parse_qs(urlsplit(self.path).query).get("format", ["json"])[0])
            elif file_match is not None:
                self._send_session_file(file_match.group(1))
            elif path == "/api/trip-status":
                self._trip_status(parse_qs(urlsplit(self.path).query).get("sha256", [""])[0])
            else:
                self._json({"files": store.list_files()})

        def _send_poll_plan(self, fmt: str) -> None:
            # `format=text`: the form read by the board (tripcore.h), same content and same ETag as the JSON.
            if fmt not in ("json", "text"):
                self._refuse(HTTPStatus.BAD_REQUEST, "format : json ou text")
            elif plan is None:
                self._json({"error": plan_error}, HTTPStatus.SERVICE_UNAVAILABLE)
            elif self.headers.get("If-None-Match", "").strip('"') == plan["etag"]:
                self._not_modified(plan["etag"])
            elif fmt == "text":
                body = poll_plan_text(plan).encode()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("ETag", f'"{plan["etag"]}"')
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self._json(plan, etag=plan["etag"])

        def _not_modified(self, etag: str) -> None:
            self.send_response(HTTPStatus.NOT_MODIFIED)
            self.send_header("ETag", f'"{etag}"')
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _send_config(self, fmt: str) -> None:
            # Text only: the board's form. No JSON, so that no other client is tempted to read the secrets.
            current, error = settings.current()
            if fmt != "text":
                self._refuse(HTTPStatus.BAD_REQUEST, "format : text")
            elif error:
                self._json({"error": error}, HTTPStatus.SERVICE_UNAVAILABLE)
            elif current is None:
                self._json({"error": "aucun réglage pour la carte"}, HTTPStatus.NOT_FOUND)
            elif self.headers.get("If-None-Match", "").strip('"') == current.etag:
                self._not_modified(current.etag)
            else:
                body = current.text.encode()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("ETag", f'"{current.etag}"')
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        def _trip_status(self, sha: str) -> None:
            if not SHA256_HEX.match(sha):
                self._refuse(HTTPStatus.BAD_REQUEST, "sha256 requis")
            else:
                # An unreadable file set aside is not a trip held: the board must keep it.
                session = store.known_trip(sha)
                known = session is not None and not session.startswith("rejected-")
                self._json({"known": known, "session": session if known else None})

        def _put_session_file(self, name: str, query: dict[str, list[str]]) -> None:
            sha = query.get("sha256", [""])[0]
            try:
                mtime_ns = int(query.get("mtime_ns", [""])[0])
            except ValueError:
                self._refuse(HTTPStatus.BAD_REQUEST, "mtime_ns requis")
                return
            if not SESSION_FILE.fullmatch(name) or not SHA256_HEX.match(sha) or mtime_ns < 0:
                self._refuse(HTTPStatus.BAD_REQUEST, "nom, sha256 ou mtime_ns refusé")
                return
            length = self._length(MAX_SESSION_FILE_BYTES)
            if length is None:
                return
            outcome = store.receive_file(name, self.rfile, length, sha, mtime_ns)
            print(f"ingest: {name} {length} octets : {outcome}", flush=True)
            if outcome == CUT:
                self.close_connection = True  # cut during the upload: nothing kept, the laptop will try again
            elif outcome == BAD_HASH:
                self._json({"error": "empreinte fausse"}, HTTPStatus.UNPROCESSABLE_ENTITY)
            elif outcome == CONFLICT:
                self._json({"error": "fichier différent déjà présent"}, HTTPStatus.CONFLICT)
            else:
                self._json({"sha256": sha, "outcome": outcome})

        def _put_archive(self, query: dict[str, list[str]], started: float) -> None:
            card, sha = query.get("card", [""])[0], query.get("sha256", [""])[0]
            try:
                first, count = int(query.get("first", [""])[0]), int(query.get("count", [""])[0])
                # Optional: the board's time, to date a capture that has no anchor yet.
                boot, uptime_ms = int(query.get("boot", ["0"])[0]), int(query.get("uptime_ms", ["0"])[0])
            except ValueError:
                self._refuse(HTTPStatus.BAD_REQUEST, "first et count requis")
                return
            ids_ok = CARD_ID.match(card) and SHA256_HEX.match(sha)
            if not ids_ok or min(first, count) < 1 or min(boot, uptime_ms) < 0:
                self._refuse(HTTPStatus.BAD_REQUEST, "card, sha256, first ou count refusé")
                return
            length = self._length(MAX_ARCHIVE_BYTES)
            if length is None:
                return
            if length != count * SECTOR_SIZE:
                self._refuse(HTTPStatus.BAD_REQUEST, "taille différente de count secteurs")
                return
            body = self._body(length)
            if body is None:
                return  # cut during the upload: nothing kept, the board will try again
            if hashlib.sha256(body).hexdigest() != sha:
                self._json({"error": "empreinte fausse"}, HTTPStatus.UNPROCESSABLE_ENTITY)
                return
            try:
                result = store.receive_archive(card, first, body, boot, uptime_ms, started)
            except ArchiveFormatError as exc:
                self._json({"error": str(exc)}, HTTPStatus.UNPROCESSABLE_ENTITY)
                return
            print(f"ingest: archive {card} {first}+{count} gardés={result.stored} trous={result.gaps}", flush=True)
            # The board only marks its sectors as sent when it sees this hash and `next`.
            self._json(
                {
                    "sha256": sha,
                    "next": result.next_seq,
                    "stored": result.stored,
                    "duplicate": result.duplicate,
                    "gaps": result.gaps,
                }
            )

        def do_PUT(self) -> None:
            # The board gives its uptime_ms at the start of the request: the reception time is taken before the body,
            # whose upload over the phone hotspot takes several seconds.
            started = time.time()
            url = urlsplit(self.path)
            file_match = SESSION_FILE_PATH.fullmatch(url.path)
            if url.path not in ("/api/trip", "/api/archive") and file_match is None:
                self._refuse(HTTPStatus.NOT_FOUND, "introuvable")
                return
            if not self._authorized():
                self._refuse(HTTPStatus.UNAUTHORIZED, "jeton refusé")
                return
            query = parse_qs(url.query)
            if file_match is not None:
                self._put_session_file(file_match.group(1), query)
                return
            if url.path == "/api/archive":
                self._put_archive(query, started)
                return
            sha = query.get("sha256", [""])[0]
            try:
                boot_id = int(query.get("boot", [""])[0])
                uptime_ms = int(query.get("uptime_ms", [""])[0])
            except ValueError:
                self._refuse(HTTPStatus.BAD_REQUEST, "boot et uptime_ms requis")
                return
            if not SHA256_HEX.match(sha):
                self._refuse(HTTPStatus.BAD_REQUEST, "sha256 requis")
                return
            length = self._length(MAX_TRIP_BYTES)
            if length is None:
                return
            body = self._body(length)
            if body is None:
                return  # cut during the upload: nothing kept, the board will try again
            if hashlib.sha256(body).hexdigest() != sha:
                self._json({"error": "empreinte fausse"}, HTTPStatus.UNPROCESSABLE_ENTITY)
                return
            stored = store.store(body, boot_id, uptime_ms, started, settle=False)
            print(f"ingest: {stored.session_id} {length} octets décodé={stored.decoded}", flush=True)
            # The board only deletes its copy when it sees this hash.
            self._json(
                {
                    "sha256": sha,
                    "session": stored.session_id,
                    "decoded": stored.decoded,
                    "duplicate": stored.duplicate,
                    "approximate_time": stored.approximate_time,
                }
            )

        def _post_live(self, query: dict[str, list[str]], started: float) -> None:
            try:
                boot, session, offset, uptime_ms = (int(query.get(k, [""])[0]) for k in LIVE_FIELDS)
            except ValueError:
                self._refuse(HTTPStatus.BAD_REQUEST, "boot, session, offset et uptime_ms requis")
                return
            if min(boot, session, offset, uptime_ms) < 0:
                self._refuse(HTTPStatus.BAD_REQUEST, "valeur négative")
                return
            length = self._length(MAX_LIVE_CHUNK_BYTES)
            if length is None:
                return
            body = self._body(length)
            if body is None:
                return  # cut during the upload: nothing kept, the board resumes at the last confirmed offset
            try:
                result = store.captures.append(boot, session, offset, body, uptime_ms, started)
            except TripFormatError as exc:
                self._json({"error": str(exc)}, HTTPStatus.UNPROCESSABLE_ENTITY)
                return
            # 409: the board and the NAS are not at the same place, the answer says where to resume.
            self._json(
                {"offset": result.offset, "session": result.session_id},
                HTTPStatus.OK if result.accepted else HTTPStatus.CONFLICT,
            )

        def do_POST(self) -> None:
            started = time.time()  # like do_PUT
            url = urlsplit(self.path)
            if url.path not in ("/api/device", "/api/trip/live"):
                self._refuse(HTTPStatus.NOT_FOUND, "introuvable")
                return
            if not self._authorized():
                self._refuse(HTTPStatus.UNAUTHORIZED, "jeton refusé")
                return
            if url.path == "/api/trip/live":
                self._post_live(parse_qs(url.query), started)
                return
            length = self._length(MAX_STATUS_BYTES)
            if length is None:
                return
            body = self._body(length)
            if body is None:
                return
            try:
                status = json.loads(body)
            except ValueError:
                status = None
            if not isinstance(status, dict):
                self._json({"error": "JSON attendu"}, HTTPStatus.BAD_REQUEST)
                return
            store.save_status(status)
            self._json({"ok": True})

    return Handler


class IngestServer(ThreadingHTTPServer):
    """Closes the trips that no longer receive anything: the board may have lost power without warning."""

    daemon_threads = True

    def __init__(self, address: tuple[str, int], handler: type[BaseHTTPRequestHandler], store: TripStore) -> None:
        super().__init__(address, handler)
        self.store = store
        self._settled_at = 0.0

    def service_actions(self) -> None:
        now = time.monotonic()
        if now - self._settled_at < SETTLE_TICK_SECONDS:
            return
        self._settled_at = now
        try:
            self.store.settle()
        except Exception as exc:
            print(f"ingest: fin de trajet impossible : {exc}", flush=True)


def make_ingest_server(
    store: TripStore, token: str, host: str, port: int, config: BoardConfigFile | None = None
) -> ThreadingHTTPServer:
    return IngestServer((host, port), make_handler(store, token, config), store)
