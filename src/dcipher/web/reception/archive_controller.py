"""Controller: the board sends its archive."""

import hashlib
import re
from collections.abc import Callable
from http import HTTPStatus

from ...application.ports.archive_format_error import ArchiveFormatError
from ...application.ports.archive_repository import CARD_ID, SECTOR_SIZE
from ...application.reception.receive_archive import ReceiveArchive
from ...domain.dating.arrival import Arrival
from ..http.http_error import HttpError
from ..http.request import Request
from ..http.response import Response

MAX_BYTES = 256 * SECTOR_SIZE  # 1 MB: the board sends 64 sectors at a time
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
        # Optional: the board's time, to date a capture that has no anchor yet. Reception time taken before the body,
        # whose upload over the hotspot takes several seconds.
        arrival = Arrival(request.int_arg("boot", 0), request.int_arg("uptime_ms", 0), request.started)
        if not CARD_ID.match(card):
            raise HttpError(HTTPStatus.BAD_REQUEST, "card refused")
        body = self._body(request, count, sha)
        try:
            result = self._receive_archive.execute(card, first, body, arrival)
        except ArchiveFormatError as exc:
            raise HttpError(HTTPStatus.UNPROCESSABLE_ENTITY, str(exc)) from None
        self._log(f"ingest: archive {card} {first}+{count} stored={result.stored} gaps={result.gaps}")
        # The board only marks its sectors as sent when it sees this hash and `next`.
        acknowledgement = {"sha256": sha, "next": result.next_seq, "stored": result.stored}
        return Response.json({**acknowledgement, "duplicate": result.duplicate, "gaps": result.gaps})

    @staticmethod
    def _body(request: Request, count: int, sha: str) -> bytes:
        if request.length(MAX_BYTES) != count * SECTOR_SIZE:
            raise HttpError(HTTPStatus.BAD_REQUEST, "size differs from count sectors")
        body = request.body(MAX_BYTES)
        if hashlib.sha256(body).hexdigest() != sha:
            raise HttpError(HTTPStatus.UNPROCESSABLE_ENTITY, "wrong hash")
        return body
