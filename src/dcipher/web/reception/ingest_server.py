"""The reception service."""

import time
from collections.abc import Callable

from ...application.ports.cutting_queue import CuttingQueue
from ..http.access import Access
from ..http.http_service import HttpService
from ..http.route import Route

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
