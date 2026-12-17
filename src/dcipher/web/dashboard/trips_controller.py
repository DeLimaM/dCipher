"""Controller: the browser asks for the list of trips."""

from ...application.trips.list_trips import ListTrips
from ...domain.analysis.measure_catalog import MEASURES
from ..http.request import Request
from ..http.response import Response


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
