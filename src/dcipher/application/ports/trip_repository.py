"""Port: the recorded trips."""

from typing import Protocol

from ...domain.analysis.trip_series import TripSeries
from ...domain.trip.recorded_signal import RecordedSignal
from ...domain.trip.trip_description import TripDescription
from ...domain.trip.trip_diagnostics import TripDiagnostics
from ...domain.trip.trip_list import TripList


class TripRepository(Protocol):
    """Reads the recorded trips, never changes them.

    Reading what a trip holds raises UnreadableTripError when its file cannot be read.
    """

    def all(self) -> TripList:
        """Every readable trip."""

    def files(self) -> set[str]:
        """The names of the trip files, every version of every trip."""

    def series(self, trip: TripDescription) -> TripSeries:
        """The samples of a trip, kept in memory for the next request: do not modify."""

    def series_once(self, trip: TripDescription) -> TripSeries:
        """The same samples without keeping them: going through every trip leaves the ones being viewed in memory."""

    def release_series(self) -> None:
        """Frees the samples kept in memory."""

    def store_series(self, trip: TripDescription) -> bool:
        """Keeps the samples in a form read back faster than the trip itself. False if it could not."""

    def signals(self, trip: TripDescription) -> list[RecordedSignal]:
        """The signals of a trip, as recorded."""

    def diagnostics(self, trip: TripDescription) -> TripDiagnostics:
        """Events, unanswered requests and recording rates of a trip."""
