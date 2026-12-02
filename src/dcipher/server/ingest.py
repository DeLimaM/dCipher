"""Reception service (NAS): the board's whole-bus archive and status, the laptop's session files.

The board sends its archive in chunks of raw sectors (`PUT /api/archive`, `core/archive.py`), stored and
acknowledged in the request, then cut into trips on a thread of their own, in arrival order (`Cutting`,
`core/tripstore.py`). It fetches its list of read requests (`/api/poll`, `core/pollplan.py`) and its settings
(`/api/config`, `core/boardconfig.py`: secrets included, never written to the logs). The table that decodes the
MediaNav dashboard's values (`/api/decode`, `core/livetable.py`, keys in `viewer/livekeys.py`) is served for the C
core `livecore`. The laptop pushes and pulls session files (`sync/sync.py`). Each client has its own token and scope:
`board` or `laptop`. Exact formats: `docs/protocols.md`. Only this service writes to the trips folder. No path to the
bus.
"""

from __future__ import annotations

import hashlib
import json
import os
import queue
import shutil
import threading
import time
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, BinaryIO

from .. import build_id
from ..core.archive import CARD_ID, SECTOR_SIZE, ArchiveFormatError, Written
from ..core.boardconfig import BoardConfigFile
from ..core.firmware import IMAGE_NAME, FirmwareFile, FirmwareImage
from ..core.livetable import LiveTableError, live_table, live_table_text
from ..core.pollplan import PollPlanError, poll_plan, poll_plan_text
from ..core.tripstore import BAD_HASH, CONFLICT, CUT, READ_CHUNK, SESSION_FILE, SHA256_HEX, TripStore
from ..core.web import (
    BINARY_TYPE,
    TEXT_TYPE,
    Access,
    HttpError,
    Network,
    Request,
    Response,
    Route,
    json_response,
    make_handler,
)
from ..viewer.livekeys import dashboard_outputs
from ..viewer.sessions import SessionStore

BOARD, LAPTOP = "board", "laptop"


MAX_STATUS_BYTES = 8192


MAX_ARCHIVE_BYTES = 256 * SECTOR_SIZE  # 1 MB: the board sends 64 sectors at a time


MAX_SESSION_FILE_BYTES = 8 * 1024**3  # whole bus: ~205 MB/h, far more than a day of driving


SETTLE_TICK_SECONDS = 15.0


PREPARE_SECONDS = 60.0  # new or changed trips get their dashboard cache within this delay


SESSION_FILE_PATH = r"/api/session-file/([^/]+)"


def _log(message: str) -> None:
    print(message, flush=True)


def _sha256_arg(request: Request, name: str = "sha256") -> str:
    value = request.arg(name)
    if not SHA256_HEX.match(value):
        raise HttpError(HTTPStatus.BAD_REQUEST, f"{name}: 64 hex digits required")
    return value


def _session_name(request: Request) -> str:
    name = request.params[0]
    if not SESSION_FILE.fullmatch(name):
        raise HttpError(HTTPStatus.BAD_REQUEST, "name refused")
    return name


def _text(body: str, etag: str, headers: dict[str, str] | None = None) -> Response:
    return Response(body.encode(), content_type=TEXT_TYPE, etag=etag, headers=headers or {})


class Cutting:
    """Cuts the stored archive into trips on its own thread, in arrival order, and closes the silent trips there.

    Cutting can decode a whole trip, or rewrite a reopened one, for a minute or more: done in the request, it would hold
    the board's acknowledgement past its timeout. One thread: chunks of a capture are cut in order, and `settle` sees
    them in the order they arrived. What is still waiting at a restart is cut again from the archive
    (`CaptureStore.resume`).
    """

    def __init__(self, store: TripStore, log: Callable[[str], None] = _log) -> None:
        self.store = store
        self.log = log
        self._queue: queue.Queue[Callable[[], None] | None] = queue.Queue()
        self._settle_waiting = threading.Event()
        self._thread = threading.Thread(target=self._run, name="cutting", daemon=True)
        self._thread.start()

    def archive(self, card: str, written: Written, boot: int, uptime_ms: int, now: float) -> None:
        """What the archive just wrote, to cut (`TripStore.cut`)."""
        self._queue.put(lambda: self.store.cut(card, written, boot, uptime_ms, now))

    def settle(self, now: float) -> None:
        """Closes the trips silent at `now` (`TripStore.settle`), once the chunks received before are cut."""
        if self._settle_waiting.is_set():
            return  # one is already waiting behind the cutting: it covers this one
        self._settle_waiting.set()

        def settle() -> None:
            self._settle_waiting.clear()
            self.store.settle(now)

        self._queue.put(settle)

    def join(self) -> None:
        """Returns once everything queued so far is done."""
        self._queue.join()

    def stop(self) -> None:
        """Ends the thread after what is already queued."""
        self._queue.put(None)
        self._thread.join()

    def _run(self) -> None:
        while (task := self._queue.get()) is not None:
            try:
                task()
            except Exception as exc:  # the thread must survive: otherwise the archive grows without any trip
                self.log(f"ingest: cannot cut the archive: {exc!r}")
            finally:
                self._queue.task_done()
        self._queue.task_done()


class Ingest:
    """The service's routes, bound to its data folder and the board settings."""

    def __init__(self, store: TripStore, config: BoardConfigFile, cutting: Cutting) -> None:
        self.store = store
        self.config = config
        self.cutting = cutting
        self.firmware = FirmwareFile(store.root / "firmware" / IMAGE_NAME)
        try:
            self.plan: dict[str, Any] | None = poll_plan(store.defs)
            self.plan_error = ""
        except PollPlanError as exc:
            self.plan, self.plan_error = None, str(exc)
            _log(f"ingest: polling list refused, the board keeps its own: {exc}")
        try:
            self.live: dict[str, Any] | None = live_table(store.defs, dashboard_outputs())
            self.live_error = ""
        except LiveTableError as exc:
            self.live, self.live_error = None, str(exc)
            _log(f"ingest: decoding table refused, the board keeps its own: {exc}")

    def routes(self) -> list[Route]:
        """Every route with the token scope it requires."""
        return [
            Route("GET", "/api/health", self.health),
            Route("GET", "/api/poll", self.poll, BOARD),
            Route("GET", "/api/decode", self.decode, BOARD),
            Route("GET", "/api/config", self.board_config, BOARD),
            Route("PUT", "/api/archive", self.archive, BOARD),
            Route("POST", "/api/device", self.device, BOARD),
            Route("GET", "/api/firmware", self.firmware_manifest, BOARD),
            Route("GET", "/api/firmware/image", self.firmware_image, BOARD),
            Route("GET", "/api/sessions", self.sessions, LAPTOP),
            Route("GET", SESSION_FILE_PATH, self.get_session_file, LAPTOP),
            Route("HEAD", SESSION_FILE_PATH, self.head_session_file, LAPTOP),
            Route("PUT", SESSION_FILE_PATH, self.put_session_file, LAPTOP),
        ]

    def health(self, _: Request) -> Response:
        """GET /api/health: alive, build, time and clock calibration."""
        # The board's clock comes from here; the laptop takes the vehicle counter calibration from it.
        now_ms = int(time.time() * 1000)
        clock = self.store.clock_offset()
        return json_response({"ok": True, "build": build_id(), "now_ms": now_ms, "clock_offset_s": clock})

    def poll(self, request: Request) -> Response:
        """GET /api/poll: the board's polling list."""
        # `format=text`: the form read by the board (tripcore.h), same content and same ETag as the JSON.
        fmt = request.arg("format", "json")
        if fmt not in ("json", "text"):
            raise HttpError(HTTPStatus.BAD_REQUEST, "format: json or text")
        if self.plan is None:
            raise HttpError(HTTPStatus.SERVICE_UNAVAILABLE, self.plan_error)
        if fmt == "text":
            return _text(poll_plan_text(self.plan), self.plan["etag"])
        return json_response(self.plan, etag=self.plan["etag"])

    def decode(self, request: Request) -> Response:
        """GET /api/decode: the table that decodes the MediaNav dashboard's values on the board."""
        # `format=text`: the form read by the board (livecore.h), same content and same ETag as the JSON.
        fmt = request.arg("format", "json")
        if fmt not in ("json", "text"):
            raise HttpError(HTTPStatus.BAD_REQUEST, "format: json or text")
        if self.live is None:
            raise HttpError(HTTPStatus.SERVICE_UNAVAILABLE, self.live_error)
        if fmt == "text":
            return _text(live_table_text(self.live), self.live["etag"])
        return json_response(self.live, etag=self.live["etag"])

    def board_config(self, request: Request) -> Response:
        """GET /api/config: the board's settings."""
        # Text only: the board's form. No JSON, so that no other client is tempted to read the secrets.
        if request.arg("format", "") != "text":
            raise HttpError(HTTPStatus.BAD_REQUEST, "format: text")
        current, error = self.config.current()
        if error:
            raise HttpError(HTTPStatus.SERVICE_UNAVAILABLE, error)
        if current is None:
            raise HttpError(HTTPStatus.NOT_FOUND, "no settings for the board")
        return _text(current.text, current.etag, {"Cache-Control": "no-store"})

    def _firmware(self) -> FirmwareImage:
        image, error = self.firmware.current()
        if error:
            raise HttpError(HTTPStatus.SERVICE_UNAVAILABLE, error)
        if image is None:
            raise HttpError(HTTPStatus.NOT_FOUND, "no firmware image published")
        return image

    def firmware_manifest(self, request: Request) -> Response:
        """GET /api/firmware: manifest of the image offered to the board."""
        # Text only, the board's form (tripota.h).
        if request.arg("format", "") != "text":
            raise HttpError(HTTPStatus.BAD_REQUEST, "format: text")
        image = self._firmware()
        return _text(image.manifest, image.etag, {"Cache-Control": "no-store"})

    def firmware_image(self, _: Request) -> Response:
        """GET /api/firmware/image: the image itself."""
        image = self._firmware()
        return Response(image.data, content_type=BINARY_TYPE, etag=image.etag, headers={"Cache-Control": "no-store"})

    def archive(self, request: Request) -> Response:
        """PUT /api/archive: sectors of the board's whole-bus archive."""
        card, sha = request.arg("card"), _sha256_arg(request)
        first, count = request.int_arg("first", minimum=1), request.int_arg("count", minimum=1)
        # Optional: the board's time, to date a capture that has no anchor yet.
        boot, uptime_ms = request.int_arg("boot", 0), request.int_arg("uptime_ms", 0)
        if not CARD_ID.match(card):
            raise HttpError(HTTPStatus.BAD_REQUEST, "card refused")
        if request.length(MAX_ARCHIVE_BYTES) != count * SECTOR_SIZE:
            raise HttpError(HTTPStatus.BAD_REQUEST, "size differs from count sectors")
        body = request.body(MAX_ARCHIVE_BYTES)
        if hashlib.sha256(body).hexdigest() != sha:
            raise HttpError(HTTPStatus.UNPROCESSABLE_ENTITY, "wrong hash")
        try:
            result = self.store.archive.receive(card, first, body)
        except ArchiveFormatError as exc:
            raise HttpError(HTTPStatus.UNPROCESSABLE_ENTITY, str(exc)) from None
        # Reception time taken before the body, whose upload over the hotspot takes several seconds.
        self.cutting.archive(card, result.written, boot, uptime_ms, request.started)
        _log(f"ingest: archive {card} {first}+{count} stored={result.stored} gaps={result.gaps}")
        # The board only marks its sectors as sent when it sees this hash and `next`.
        ack = {"sha256": sha, "next": result.next_seq, "stored": result.stored}
        return json_response({**ack, "duplicate": result.duplicate, "gaps": result.gaps})

    def device(self, request: Request) -> Response:
        """POST /api/device: the board's status."""
        try:
            status = json.loads(request.body(MAX_STATUS_BYTES))
        except ValueError:
            status = None
        if not isinstance(status, dict):
            raise HttpError(HTTPStatus.BAD_REQUEST, "JSON object expected")
        self.store.save_status(status)
        return json_response({"ok": True})

    def sessions(self, _: Request) -> Response:
        """GET /api/sessions: session files held by the NAS."""
        return json_response({"files": self.store.list_files()})

    def get_session_file(self, request: Request) -> Response:
        """GET /api/session-file/name: one session file."""
        path = self.store.sessions / _session_name(request)
        if not path.is_file():
            raise HttpError(HTTPStatus.NOT_FOUND, "not found")
        fh = path.open("rb")
        info = os.fstat(fh.fileno())
        digest = hashlib.file_digest(fh, "sha256").hexdigest()
        fh.seek(0)

        def send(out: BinaryIO) -> None:
            with fh:
                shutil.copyfileobj(fh, out, READ_CHUNK)

        headers = {"Content-Length": str(info.st_size), "X-Content-SHA256": digest, "X-Mtime-Ns": str(info.st_mtime_ns)}
        return Response(content_type=BINARY_TYPE, headers=headers, stream=send)

    def head_session_file(self, request: Request) -> Response:
        """HEAD /api/session-file/name: whether the file extends the laptop's copy."""
        # The laptop asks whether a session file extends its copy (trip completed after it pulled it):
        # 200 if the first `prefix_size` bytes have the hash `prefix_sha256`, 409 otherwise. Never a body.
        name, sha = _session_name(request), _sha256_arg(request, "prefix_sha256")
        left = request.int_arg("prefix_size")
        path = self.store.sessions / name
        if not path.is_file():
            return Response(status=HTTPStatus.NOT_FOUND)
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            while left and (chunk := fh.read(min(READ_CHUNK, left))):
                digest.update(chunk)
                left -= len(chunk)
        same = not left and digest.hexdigest() == sha
        return Response(status=HTTPStatus.OK if same else HTTPStatus.CONFLICT)

    def put_session_file(self, request: Request) -> Response:
        """PUT /api/session-file/name: a session file from the laptop."""
        name, sha = _session_name(request), _sha256_arg(request)
        mtime_ns = request.int_arg("mtime_ns")
        length = request.length(MAX_SESSION_FILE_BYTES)
        outcome = self.store.receive_file(name, request.stream, length, sha, mtime_ns)
        request.body_read = outcome != CUT  # cut during the upload: nothing kept, the laptop will try again
        _log(f"ingest: {name} {length} bytes: {outcome}")
        if outcome == BAD_HASH:
            raise HttpError(HTTPStatus.UNPROCESSABLE_ENTITY, "wrong hash")
        if outcome == CONFLICT:
            raise HttpError(HTTPStatus.CONFLICT, "a different file is already there")
        return json_response({"sha256": sha, "outcome": outcome})


def prepare_forever(
    sessions: SessionStore, stop: threading.Event, every: float = PREPARE_SECONDS, log: Callable[[str], None] = _log
) -> None:
    """Keeps the dashboard's per-trip cache filled until `stop` is set (sessions.py, `prepare`).

    Runs in its own thread: computing a long trip never holds up reception. The NAS dashboard reads the sessions folder
    read-only and cannot fill this cache itself.
    """
    while True:
        try:
            sessions.prepare()
        except Exception as exc:
            log(f"ingest: cannot prepare the dashboard cache: {exc}")
        if stop.wait(every):
            return


def token_access(board_token: str, laptop_token: str, allow_from: tuple[Network, ...] = ()) -> Access:
    """Access of the reception service: each token its own scope, never the same token for both."""
    if board_token == laptop_token:
        raise ValueError("the board and laptop tokens must differ")
    return Access(networks=allow_from, tokens={board_token: frozenset({BOARD}), laptop_token: frozenset({LAPTOP})})


class IngestServer(ThreadingHTTPServer):
    """Closes the trips that no longer receive anything: the board may have lost power without warning."""

    daemon_threads = True

    def __init__(
        self, address: tuple[str, int], handler: type[BaseHTTPRequestHandler], store: TripStore, cutting: Cutting
    ) -> None:
        super().__init__(address, handler)
        self.store = store
        self.cutting = cutting
        self._settled_at = 0.0

    def service_actions(self) -> None:
        """Between requests: asks the cutting thread to close the trips that no longer receive anything."""
        now = time.monotonic()
        if now - self._settled_at < SETTLE_TICK_SECONDS:
            return
        self._settled_at = now
        self.cutting.settle(time.time())

    def server_close(self) -> None:
        """Also ends the cutting thread, once what it holds is cut."""
        super().server_close()
        self.cutting.stop()


def make_ingest_server(
    store: TripStore,
    access: Access,
    host: str,
    port: int,
    config: BoardConfigFile | None = None,
    log: Callable[[str], None] | None = _log,
) -> ThreadingHTTPServer:
    """The reception service on `host:port`; refusals go to `log`."""
    cutting = Cutting(store)
    handler = make_handler("ingest", Ingest(store, config or BoardConfigFile(None), cutting).routes(), access, log)
    return IngestServer((host, port), handler, store, cutting)
