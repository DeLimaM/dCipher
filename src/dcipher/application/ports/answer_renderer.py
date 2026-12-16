"""Port: how an answer is put in the form the browser reads."""

from typing import Protocol

from ...domain.trip.trip_description import TripDescription
from ...domain.trip.trip_list import TripList
from .rendered_answer import RenderedAnswer


class AnswerRenderer(Protocol):
    """Computes answers, ready to send. Raises UnreadableTripError when a trip cannot be read."""

    def of_trip(self, trip: TripDescription, kind: str) -> RenderedAnswer:
        """The answer `kind` about the whole trip."""

    def of_all(self, trips: TripList) -> RenderedAnswer:
        """The summary of `trips`."""
