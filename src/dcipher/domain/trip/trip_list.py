"""The recorded trips."""

from __future__ import annotations

from collections.abc import Iterable, Iterator

from .trip_description import TRIP, TripDescription


class TripList:
    """Trips, newest first, one version of each."""

    def __init__(self, trips: Iterable[TripDescription]) -> None:
        self._trips = tuple(trips)

    @classmethod
    def of_versions(cls, versions: Iterable[TripDescription]) -> TripList:
        """One version per trip: incomplete, else recomputed, else original."""
        by_id: dict[str, list[TripDescription]] = {}
        for version in versions:
            by_id.setdefault(version.id, []).append(version)
        return cls(sorted(map(cls._chosen, by_id.values()), key=lambda trip: trip.started or "", reverse=True))

    @staticmethod
    def _chosen(versions: list[TripDescription]) -> TripDescription:
        incomplete = [version for version in versions if version.incomplete]
        redecoded = [version for version in versions if version.redecoded]
        return (incomplete or redecoded or versions)[0]

    def __iter__(self) -> Iterator[TripDescription]:
        return iter(self._trips)

    def __len__(self) -> int:
        return len(self._trips)

    def find(self, session_id: str) -> TripDescription | None:
        """The trip with this identifier, if any."""
        return next((trip for trip in self._trips if trip.id == session_id), None)

    def complete(self) -> TripList:
        """The trips and tests that receive nothing more."""
        return TripList(trip for trip in self._trips if not trip.incomplete)

    def finished(self) -> TripList:
        """What the All trips tab adds up: the complete trips, not stationary tests."""
        return TripList(trip for trip in self.complete() if trip.kind == TRIP)
