"""The additive summaries of the trips, in memory and on disk."""

import threading

from ...domain.analysis.trip_totals import TripTotals
from ...domain.trip.trip_description import TripDescription
from ...domain.trip.trip_list import TripList
from .totals_codec import TotalsCodec
from .trip_cache import TripCache

KIND = "totals"


class TotalsStore:
    """Keeps the summary of each trip: a few KB, in memory as long as this version of the trip exists."""

    def __init__(self, cache: TripCache) -> None:
        self._cache = cache
        self._memory: dict[tuple[str, str], TripTotals] = {}
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._memory)

    def find(self, trip: TripDescription) -> TripTotals | None:
        """The summary of this version of the trip, if it was kept."""
        with self._lock:
            found = self._memory.get(trip.version)
        if found is not None:
            return found
        stored = self._cache.get(trip.file, KIND, trip.stamp)
        if stored is None:
            return None
        return self._remember(trip, TotalsCodec.from_json(stored))

    def save(self, trip: TripDescription, totals: TripTotals) -> None:
        """Keeps a summary."""
        self._cache.put(trip.file, KIND, trip.stamp, TotalsCodec.to_json(totals))
        self._remember(trip, totals)

    def forget_others(self, trips: TripList) -> None:
        """Frees the memory of the trips recomputed or deleted."""
        wanted = {trip.version for trip in trips}
        with self._lock:
            self._memory = {version: totals for version, totals in self._memory.items() if version in wanted}

    def _remember(self, trip: TripDescription, totals: TripTotals) -> TripTotals:
        with self._lock:
            self._memory[trip.version] = totals
        return totals
