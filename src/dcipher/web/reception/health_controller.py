"""Controller: the board checks that the NAS answers, and what time it is."""

import time

from ... import build_id
from ...application.ports.clock_repository import ClockRepository
from ..http.request import Request
from ..http.response import Response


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
