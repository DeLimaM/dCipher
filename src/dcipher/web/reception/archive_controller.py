"""Controller: the board sends its archive."""

import hashlib
import re
import zlib
from collections.abc import Callable
from http import HTTPStatus

from ...application.ports.archive_format_error import ArchiveFormatError
from ...application.ports.archive_repository import CARD_ID, SECTOR_SIZE
from ...application.reception.receive_archive import ReceiveArchive
from ...domain.dating.arrival import Arrival
from ..http.http_error import HttpError
from ..http.request import Request
from ..http.response import Response

MAX_SECTORS = 256  # 1 MiB of sectors per request; the board sends 128 at a time
MAX_BYTES = MAX_SECTORS * SECTOR_SIZE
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
        if not compressed and request.length(MAX_BYTES) != size:
            raise HttpError(HTTPStatus.BAD_REQUEST, "size differs from count sectors")
        body = request.body(MAX_BYTES)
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
