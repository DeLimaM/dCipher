"""The requests of the board."""

import hashlib
import json
import re
import time
import zlib
from collections.abc import Callable
from http import HTTPStatus
from typing import Protocol

from .. import build_id
from ..application.board import BoardConfigRepository, FirmwareRepository, SaveBoardStatus
from ..application.reception import (
    CARD_ID,
    SECTOR_SIZE,
    ArchiveFormatError,
    ClockRepository,
    CuttingQueue,
    ReceiveArchive,
)
from ..domain.board.served import FirmwareImage
from ..domain.board.status import StatusBlock
from ..domain.dating import Arrival
from .http.messages import BINARY_TYPE, Access, HttpError, Request, Response, Route
from .http.server import HttpService

MAX_SECTORS = 256  # 1 MiB of sectors per request; the board sends 128 at a time
ARCHIVE_MAX_BYTES = MAX_SECTORS * SECTOR_SIZE
DEFLATE = "deflate"  # `enc`: the body is the sectors in a zlib stream (RFC 1950)
SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")


class ArchiveController:
    """Receives sectors of the board's whole-bus archive: `PUT /api/archive`."""

    def __init__(self, receive_archive: ReceiveArchive, log: Callable[[str], None]) -> None:
        self._receive_archive = receive_archive
        self._log = log

    def put(self, request: Request) -> Response:
        """Has the sectors kept, and acknowledges them."""
        card, sha = request.arg("card"), request.arg("sha256")
        if not SHA256_HEX.match(sha):
            raise HttpError(HTTPStatus.BAD_REQUEST, "sha256: 64 hex digits required")
        first, count = request.int_arg("first", minimum=1), request.int_arg("count", minimum=1)
        if count > MAX_SECTORS:
            raise HttpError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, f"count: {MAX_SECTORS} at most")
        encoding = request.arg("enc", "")
        if encoding not in ("", DEFLATE):
            raise HttpError(HTTPStatus.BAD_REQUEST, "enc: deflate or nothing")
        # Optional: the board's time, to date a capture that has no anchor yet. Reception time taken before the body,
        # whose upload over the hotspot takes several seconds.
        arrival = Arrival(request.int_arg("boot", 0), request.int_arg("uptime_ms", 0), request.started)
        if not CARD_ID.match(card):
            raise HttpError(HTTPStatus.BAD_REQUEST, "card refused")
        body = self._body(request, count, sha, compressed=encoding == DEFLATE)
        try:
            result = self._receive_archive.execute(card, first, body, arrival)
        except ArchiveFormatError as exc:
            raise HttpError(HTTPStatus.UNPROCESSABLE_ENTITY, str(exc)) from None
        self._log(f"ingest: archive {card} {first}+{count} stored={result.stored} gaps={result.gaps}")
        # The board only marks its sectors as sent when it sees this hash and `next`.
        acknowledgement = {"sha256": sha, "next": result.next_seq, "stored": result.stored}
        return Response.json({**acknowledgement, "duplicate": result.duplicate, "gaps": result.gaps})

    @staticmethod
    def _body(request: Request, count: int, sha: str, *, compressed: bool) -> bytes:
        """The sectors as the board holds them, whose hash `sha` covers, compressed or not on the way."""
        size = count * SECTOR_SIZE
        if not compressed and request.length(ARCHIVE_MAX_BYTES) != size:
            raise HttpError(HTTPStatus.BAD_REQUEST, "size differs from count sectors")
        body = request.body(ARCHIVE_MAX_BYTES)
        if compressed:
            body = ArchiveController._inflate(body, size)
        if hashlib.sha256(body).hexdigest() != sha:
            raise HttpError(HTTPStatus.UNPROCESSABLE_ENTITY, "wrong hash")
        return body

    @staticmethod
    def _inflate(packed: bytes, size: int) -> bytes:
        """The `size` bytes a zlib stream holds: 400 if it is broken, holds another size or goes on after its end."""
        inflater = zlib.decompressobj()
        try:
            body = inflater.decompress(packed, size + 1)
        except zlib.error:
            raise HttpError(HTTPStatus.BAD_REQUEST, "deflate stream broken") from None
        if len(body) != size or not inflater.eof or inflater.unused_data:
            raise HttpError(HTTPStatus.BAD_REQUEST, "deflate stream differs from count sectors")
        return body


class BoardConfigController:
    """Serves the settings of the board, secrets included, never written to the logs: `GET /api/config?format=text`."""

    def __init__(self, settings: BoardConfigRepository) -> None:
        self._settings = settings

    def get(self, request: Request) -> Response:
        """The settings, as text only: no JSON, so that no other client is tempted to read the secrets."""
        if request.arg("format", "") != "text":
            raise HttpError(HTTPStatus.BAD_REQUEST, "format: text")
        current, error = self._settings.current()
        if error:
            raise HttpError(HTTPStatus.SERVICE_UNAVAILABLE, error)
        if current is None:
            raise HttpError(HTTPStatus.NOT_FOUND, "no settings for the board")
        return Response.text(current.text, current.etag, {"Cache-Control": "no-store"})


class BoardTable(Protocol):
    """A table drawn from the definitions, in its two forms."""

    @property
    def etag(self) -> str:
        """Identifies the content."""

    def to_json(self) -> dict[str, object]:
        """The form people read."""

    def to_text(self) -> str:
        """The form the board reads."""


STATUS_MAX_BYTES = 8192


class DeviceController:
    """Receives the status of the board: `POST /api/device`."""

    def __init__(self, save_board_status: SaveBoardStatus) -> None:
        self._save_board_status = save_board_status

    def post(self, request: Request) -> Response:
        """Has the status kept, and acknowledges the wake-up records it carries."""
        acknowledged = self._save_board_status.execute(self._message(request), time.time())
        if acknowledged is None:
            return Response.json({"ok": True})
        return Response.json({"ok": True, "wakes_ack": acknowledged})

    def _message(self, request: Request) -> StatusBlock:
        try:
            message = json.loads(request.body(STATUS_MAX_BYTES))
        except ValueError:
            message = None
        if not isinstance(message, dict):
            raise HttpError(HTTPStatus.BAD_REQUEST, "JSON object expected")
        return StatusBlock(message)


class FirmwareController:
    """Serves the published image: `GET /api/firmware` describes it, `GET /api/firmware/image` sends it."""

    def __init__(self, firmware: FirmwareRepository) -> None:
        self._firmware = firmware

    def manifest(self, request: Request) -> Response:
        """Version, size and hash of the image, as text only: the board's form (`tripota.h`)."""
        if request.arg("format", "") != "text":
            raise HttpError(HTTPStatus.BAD_REQUEST, "format: text")
        image = self._published()
        return Response.text(image.manifest, image.etag, {"Cache-Control": "no-store"})

    def image(self, _: Request) -> Response:
        """The image itself."""
        image = self._published()
        return Response(image.data, content_type=BINARY_TYPE, etag=image.etag, headers={"Cache-Control": "no-store"})

    def _published(self) -> FirmwareImage:
        image, error = self._firmware.current()
        if error:
            raise HttpError(HTTPStatus.SERVICE_UNAVAILABLE, error)
        if image is None:
            raise HttpError(HTTPStatus.NOT_FOUND, "no firmware image published")
        return image


class HealthController:
    """Answers with the running version and the time, the board's only clock: `GET /api/health`."""

    def __init__(self, clock: ClockRepository) -> None:
        self._clock = clock

    def get(self, _: Request) -> Response:
        """Alive, build, time, offset between the vehicle's minute counter and real time, and whether archive chunks may
        come compressed (`enc=deflate`): the board only compresses for a NAS that says so."""
        now_ms = int(time.time() * 1000)
        offset = self._clock.read().offset_s
        return Response.json(
            {"ok": True, "build": build_id(), "now_ms": now_ms, "archive_deflate": True, "clock_offset_s": offset}
        )


SETTLE_TICK_SECONDS = 15.0


class IngestServer(HttpService):
    """Closes the trips that no longer receive anything: the board may have lost power without warning."""

    def __init__(
        self,
        address: tuple[str, int],
        routes: list[Route],
        access: Access,
        cutting: CuttingQueue,
        log: Callable[[str], None] | None,
    ) -> None:
        super().__init__("ingest", address, routes, access, log)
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


class TableController:
    """Serves one table: what to ask the car (`GET /api/poll`), or how to decode the dashboard (`GET /api/decode`).

    `format=text`: the form read by the board, same content and same ETag as the JSON.
    """

    def __init__(self, table: BoardTable | None, error: str) -> None:
        """`error`: why there is no table."""
        self._table = table
        self._error = error

    def get(self, request: Request) -> Response:
        """The table, in the form asked."""
        form = request.arg("format", "json")
        if form not in ("json", "text"):
            raise HttpError(HTTPStatus.BAD_REQUEST, "format: json or text")
        if self._table is None:
            raise HttpError(HTTPStatus.SERVICE_UNAVAILABLE, self._error)
        if form == "text":
            return Response.text(self._table.to_text(), self._table.etag)
        return Response.json(self._table.to_json(), etag=self._table.etag)
