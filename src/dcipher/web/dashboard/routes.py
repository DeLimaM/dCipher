"""The requests of the browser."""

import math
import re
from http import HTTPStatus
from typing import Protocol

from ... import build_id
from ...application.trips import TripLibrary
from ...domain.analysis.measure_catalog import MEASURES
from ..http.cache import ResponseCache
from ..http.messages import HttpError, Request, Response, Route
from .answers import STATS, TripAnswers


class InterfaceFiles(Protocol):
    """Gives the files the browser loads."""

    def version(self, name: str) -> tuple[int, int]:
        """Changes when the file `name` changes."""

    def read(self, name: str) -> bytes:
        """The content of the file `name`."""


GZIP_LEVEL = 6  # compressed only once, then served again
# Embedded (OFL licence: Figtree.LICENSE), every weight in one file: no network in the car.
FONT = "figtree"
SCRIPTS = (
    "theme",
    "state",
    "dom",
    "icons",
    "formats",
    "values",
    "tooltip",
    "plot",
    "gauges",
    "lamps",
    "view",
    "trips",
    "playback",
    "dash",
    "measures",
    "stats",
    "alltrips",
    "diagnostics",
    "pointer",
    "board",
    "app",
)
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    **{f"/{name}.js": (f"{name}.js", "text/javascript; charset=utf-8") for name in SCRIPTS},
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/logo.svg": ("logo.svg", "image/svg+xml"),
    f"/{FONT}.woff2": (f"{FONT}.woff2", "font/woff2"),
}


def static_routes(files: InterfaceFiles, memory: ResponseCache) -> list[Route]:
    """One route per file of the interface, read again when it changes."""

    def get_file(request: Request) -> Response:
        name, content_type = STATIC_FILES[request.path]
        return memory.fetch(
            ("static", name, *files.version(name)),
            lambda: Response.hashed(files.read(name), content_type, GZIP_LEVEL),
        )

    return [Route("GET", re.escape(path), get_file) for path in STATIC_FILES]


def get_health(request: Request) -> Response:
    """`GET /api/health`: alive, and the build."""
    return Response.revalidated_json(request, {"ok": True, "build": build_id()})


class TripRoutes:
    """The requests about the recorded trips."""

    def __init__(self, trips: TripLibrary, answers: TripAnswers, defs_version: str) -> None:
        self._trips = trips
        self._answers = answers
        self._defs_version = defs_version

    def routes(self) -> list[Route]:
        """The route of each request."""
        return [
            Route("GET", "/api/sessions", self.get_list),
            Route("GET", "/api/overall", self.get_all_trips),
            Route("GET", r"/api/session/([^/]+)/(data|stats|events)", self.get_trip),
        ]

    def get_list(self, request: Request) -> Response:
        """`GET /api/sessions`: every trip, the version of the definitions, and the measures the pages show."""
        value = {
            "sessions": [trip.to_json() for trip in self._trips.all()],
            "defs_version": self._defs_version,
            "measures": [measure.to_json() for measure in MEASURES],
        }
        return Response.revalidated_json(request, value)

    def get_all_trips(self, _: Request) -> Response:
        """`GET /api/overall`: the sum of the trips."""
        return self._answers.of_all(self._trips.all().driven())

    def get_trip(self, request: Request) -> Response:
        """`GET /api/session/<trip>/(data|stats|events)`: the whole trip, or its statistics between `from` and `to`
        (seconds since its start)."""
        session_id, kind = request.params
        trip = self._trips.all().find(session_id)
        if trip is None:
            raise HttpError(HTTPStatus.NOT_FOUND, "unknown session")
        if kind == STATS and ("from" in request.query or "to" in request.query):
            return self._answers.of_window(trip, *trip.window(_seconds(request, "from"), _seconds(request, "to")))
        return self._answers.of_trip(trip, kind)


def _seconds(request: Request, name: str) -> float | None:
    """A bound of the query string, None if missing or invalid."""
    try:
        value = float(request.arg(name, ""))
    except ValueError:
        return None
    return value if math.isfinite(value) else None
