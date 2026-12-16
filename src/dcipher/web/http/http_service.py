"""A service that answers HTTP requests."""

from collections.abc import Callable
from http.server import ThreadingHTTPServer

from .access import Access
from .route import Route
from .service_handler import ServiceHandler


class HttpService(ThreadingHTTPServer):
    """Serves `routes` under `access`, one thread per connection; `log` receives the refusals."""

    daemon_threads = True

    def __init__(
        self,
        name: str,
        address: tuple[str, int],
        routes: list[Route],
        access: Access,
        log: Callable[[str], None] | None,
    ) -> None:
        super().__init__(address, ServiceHandler.serving(name, routes, access, log))
