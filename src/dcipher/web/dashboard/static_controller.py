"""Controller: the browser loads the interface."""

import re

from ..http.request import Request
from ..http.response import Response
from ..http.response_cache import ResponseCache
from ..http.route import Route
from .interface_files import InterfaceFiles

GZIP_LEVEL = 6  # compressed only once, then served again
# Embedded fonts (B612; OFL licence: B612.LICENSE): no network in the car.
# Embedded fonts (B612; OFL licence: B612.LICENSE): no network in the car.
FONTS = ("b612-400", "b612-700")
SCRIPTS = (
    "theme",
    "base",
    "plot",
    "cluster",
    "gauges",
    "dash",
    "stats",
    "diagnostics",
    "trips",
    "view",
    "pointer",
    "app",
    "board",
)
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    **{f"/{name}.js": (f"{name}.js", "text/javascript; charset=utf-8") for name in SCRIPTS},
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/logo.svg": ("logo.svg", "image/svg+xml"),
    **{f"/{name}.woff2": (f"{name}.woff2", "font/woff2") for name in FONTS},
}


class StaticController:
    """Serves the interface files, read again when they change."""

    def __init__(self, files: InterfaceFiles, responses: ResponseCache) -> None:
        self._files = files
        self._responses = responses

    def routes(self) -> list[Route]:
        """One route per file."""
        return [Route("GET", re.escape(path), self.get) for path in STATIC_FILES]

    def get(self, request: Request) -> Response:
        """The file of this path."""
        name, content_type = STATIC_FILES[request.path]
        return self._responses.fetch(
            ("static", name, *self._files.version(name)),
            lambda: Response.hashed(self._files.read(name), content_type, GZIP_LEVEL),
        )
