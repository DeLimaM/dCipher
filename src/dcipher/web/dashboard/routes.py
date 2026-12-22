"""The requests of the browser."""

import math
import re
from http import HTTPStatus
from typing import Protocol

from ... import build_id
from ...application.answers import STATS, ListTrips
from ...domain.analysis.measure_catalog import MEASURES
from ...domain.trips import TripDescription
from ..http.cache import ResponseCache
from ..http.messages import HttpError, Request, Response, Route
from .answers import TripAnswers, VersionedResponses


class InterfaceFiles(Protocol):
    """Gives the files the browser loads."""

    def version(self, name: str) -> tuple[int, int]:
        """Changes when the file `name` changes."""

    def read(self, name: str) -> bytes:
        """The content of the file `name`."""


GZIP_LEVEL = 6  # compressed only once, then served again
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


class HealthController:
    """Answers with the running version: `GET /api/health`."""

    def get(self, request: Request) -> Response:
        """Alive, and the build."""
        return Response.revalidated_json(request, {"ok": True, "build": build_id()})


class TripsController:
    """Answers with every trip and the measures the pages show: `GET /api/sessions`."""

    def __init__(self, list_trips: ListTrips, defs_version: str | None) -> None:
        self._list_trips = list_trips
        self._defs_version = defs_version

    def get(self, request: Request) -> Response:
        """Trips, version of the definitions, measures."""
        value = {
            "sessions": [trip.to_json() for trip in self._list_trips.execute()],
            "defs_version": self._defs_version,
            "measures": [measure.to_json() for measure in MEASURES],
        }
        return Response.revalidated_json(request, value)


class TripController:
    """Answers about one trip: `GET /api/session/<trip>/(data|stats|events)`, `stats` with optional bounds."""

    def __init__(self, list_trips: ListTrips, answers: TripAnswers, responses: VersionedResponses) -> None:
        self._list_trips = list_trips
        self._answers = answers
        self._responses = responses

    def get(self, request: Request) -> Response:
        """The whole trip, or its statistics between `from` and `to` (seconds since its start)."""
        session_id, kind = request.params
        trip = self._find(session_id)
        if kind == STATS and ("from" in request.query or "to" in request.query):
            window = trip.window(self._seconds(request, "from"), self._seconds(request, "to"))
            return self._responses.fetch([trip], (kind, window), lambda: self._answers.of_window(trip, *window))
        return self._responses.fetch([trip], (kind,), lambda: self._answers.of_trip(trip, kind))

    def _find(self, session_id: str) -> TripDescription:
        trip = self._list_trips.execute().find(session_id)
        if trip is None:
            raise HttpError(HTTPStatus.NOT_FOUND, "unknown session")
        return trip

    @staticmethod
    def _seconds(request: Request, name: str) -> float | None:
        """A bound of the query string, None if missing or invalid."""
        try:
            value = float(request.arg(name, ""))
        except ValueError:
            return None
        return value if math.isfinite(value) else None


class AllTripsController:
    """Answers with the sum of the finished trips: `GET /api/overall`."""

    def __init__(self, list_trips: ListTrips, answers: TripAnswers, responses: VersionedResponses) -> None:
        self._list_trips = list_trips
        self._answers = answers
        self._responses = responses

    def get(self, _: Request) -> Response:
        """The All trips page."""
        trips = self._list_trips.execute().finished()
        return self._responses.fetch(trips, ("overall",), lambda: self._answers.of_all(trips))
