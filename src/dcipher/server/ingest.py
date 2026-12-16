"""Reception service (NAS): the board's whole-bus archive and status.

The board sends its archive in chunks of raw sectors (`PUT /api/archive`, `core/archive.py`), stored and
acknowledged in the request, then cut into trips on a thread of their own, in arrival order (`Cutting`,
`core/tripstore.py`). It fetches its list of read requests (`/api/poll`, `PollPlan`) and its settings
(`/api/config`, `core/boardconfig.py`: secrets included, never written to the logs). The table that decodes the
MediaNav dashboard's values (`/api/decode`, `LiveTable`, keys in `DashboardTable`) is served for the C
core `livecore`. Every route but `/api/health` requires the board's token. Exact formats: `docs/protocols.md`. Only
this service writes to the trips folder. No path to the bus.
"""

from __future__ import annotations

import hashlib
import queue
import threading
import time
from collections.abc import Callable, Iterable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .. import build_id
from ..application.board.save_board_status import SaveBoardStatus
from ..application.ports.archive_format_error import ArchiveFormatError
from ..application.ports.written_piece import WrittenPiece
from ..core.boardconfig import BoardConfigFile
from ..core.firmware import IMAGE_NAME, FirmwareFile, FirmwareImage
from ..core.tripstore import SHA256_HEX, TripStore
from ..domain.boardtables.live_table import LiveTable
from ..domain.boardtables.live_table_error import LiveTableError
from ..domain.boardtables.poll_plan import PollPlan
from ..domain.boardtables.poll_plan_error import PollPlanError
from ..infrastructure.archive.sector_parser import CARD_ID, SECTOR_SIZE
from ..infrastructure.board.boot_journal import BootJournal
from ..infrastructure.board.device_status_file import DeviceStatusFile
from ..infrastructure.board.heap_journal import HeapJournal
from ..infrastructure.board.wake_journal import WakeJournal
from ..viewer.answers import TripAnswers
from ..viewer.livekeys import DashboardTable
from ..web.http.access import Access, Network
from ..web.http.http_error import HttpError
from ..web.http.request import Request
from ..web.http.response import BINARY_TYPE, Response
from ..web.http.route import Route
from ..web.http.service_handler import ServiceHandler
from ..web.reception.device_controller import DeviceController

BOARD = "board"


MAX_ARCHIVE_BYTES = 256 * SECTOR_SIZE  # 1 MB: the board sends 64 sectors at a time


SETTLE_TICK_SECONDS = 15.0


PREPARE_SECONDS = 60.0  # new or changed trips get their dashboard cache within this delay


def _log(message: str) -> None:
    print(message, flush=True)


def _sha256_arg(request: Request, name: str = "sha256") -> str:
    value = request.arg(name)
    if not SHA256_HEX.match(value):
        raise HttpError(HTTPStatus.BAD_REQUEST, f"{name}: 64 hex digits required")
    return value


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

    def archive(self, card: str, written: Iterable[WrittenPiece], boot: int, uptime_ms: int, now: float) -> None:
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
        self.device = DeviceController(
            SaveBoardStatus(
                wakes=WakeJournal(store.status / "wakes.jsonl"),
                boots=BootJournal(store.status / "boots.jsonl"),
                memory=HeapJournal(store.status / "heap.jsonl"),
                last_status=DeviceStatusFile(store.status / "device.json"),
            )
        )
        try:
            self.plan: PollPlan | None = PollPlan.of(store.defs)
            self.plan_error = ""
        except PollPlanError as exc:
            self.plan, self.plan_error = None, str(exc)
            _log(f"ingest: polling list refused, the board keeps its own: {exc}")
        try:
            self.live: LiveTable | None = DashboardTable(store.defs).table()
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
            Route("POST", "/api/device", self.device.post, BOARD),
            Route("GET", "/api/firmware", self.firmware_manifest, BOARD),
            Route("GET", "/api/firmware/image", self.firmware_image, BOARD),
        ]

    def health(self, _: Request) -> Response:
        """GET /api/health: alive, build, time and clock calibration."""
        # The board's clock comes from here.
        now_ms = int(time.time() * 1000)
        clock = self.store.clock_offset()
        return Response.json({"ok": True, "build": build_id(), "now_ms": now_ms, "clock_offset_s": clock})

    def poll(self, request: Request) -> Response:
        """GET /api/poll: the board's polling list."""
        # `format=text`: the form read by the board (tripcore.h), same content and same ETag as the JSON.
        fmt = request.arg("format", "json")
        if fmt not in ("json", "text"):
            raise HttpError(HTTPStatus.BAD_REQUEST, "format: json or text")
        if self.plan is None:
            raise HttpError(HTTPStatus.SERVICE_UNAVAILABLE, self.plan_error)
        if fmt == "text":
            return Response.text(self.plan.to_text(), self.plan.etag)
        return Response.json(self.plan.to_json(), etag=self.plan.etag)

    def decode(self, request: Request) -> Response:
        """GET /api/decode: the table that decodes the MediaNav dashboard's values on the board."""
        # `format=text`: the form read by the board (livecore.h), same content and same ETag as the JSON.
        fmt = request.arg("format", "json")
        if fmt not in ("json", "text"):
            raise HttpError(HTTPStatus.BAD_REQUEST, "format: json or text")
        if self.live is None:
            raise HttpError(HTTPStatus.SERVICE_UNAVAILABLE, self.live_error)
        if fmt == "text":
            return Response.text(self.live.to_text(), self.live.etag)
        return Response.json(self.live.to_json(), etag=self.live.etag)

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
        return Response.text(current.text, current.etag, {"Cache-Control": "no-store"})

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
        return Response.text(image.manifest, image.etag, {"Cache-Control": "no-store"})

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
        return Response.json({**ack, "duplicate": result.duplicate, "gaps": result.gaps})


class Preparing:
    """Keeps the dashboard's answers ready on disk (`TripAnswers.prepare`), on its own thread: computing a long trip
    never holds up reception. The NAS dashboard reads the sessions folder read-only and cannot fill this cache itself.
    """

    def __init__(self, answers: TripAnswers, every: float = PREPARE_SECONDS, log: Callable[[str], None] = _log) -> None:
        self.answers = answers
        self.every = every
        self.log = log
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="prepare", daemon=True)

    def start(self) -> None:
        """Starts the thread."""
        self._thread.start()

    def stop(self) -> None:
        """No further pass; the one under way ends with the process."""
        self._stop.set()

    def _run(self) -> None:
        while True:
            try:
                self.answers.prepare()
            except Exception as exc:
                self.log(f"ingest: cannot prepare the dashboard cache: {exc}")
            if self._stop.wait(self.every):
                return


def token_access(board_token: str, allow_from: tuple[Network, ...] = ()) -> Access:
    """Access of the reception service: the board's token opens the board's routes."""
    return Access(networks=allow_from, tokens={board_token: frozenset({BOARD})})


class IngestServer(ThreadingHTTPServer):
    """Closes the trips that no longer receive anything: the board may have lost power without warning."""

    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        handler: Callable[..., BaseHTTPRequestHandler],
        store: TripStore,
        cutting: Cutting,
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
    handler = ServiceHandler.serving(
        "ingest", Ingest(store, config or BoardConfigFile(None), cutting).routes(), access, log
    )
    return IngestServer((host, port), handler, store, cutting)
