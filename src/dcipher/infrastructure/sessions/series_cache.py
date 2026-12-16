"""The samples of the last trips read."""

import threading
from collections import OrderedDict

from ...domain.analysis.trip_series import TripSeries

MAX_CACHED_SERIES = 4  # trips kept in memory for the statistics of a span
MAX_CACHED_SAMPLES = 2_500_000  # about 200 MB: the NAS has little memory to spare; the trip being read always stays


class SeriesCache:
    """Samples in memory by trip version, the least recently read removed first."""

    def __init__(self) -> None:
        self._series: OrderedDict[tuple[str, str], TripSeries] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, version: tuple[str, str]) -> TripSeries | None:
        """The samples of this version of a trip, if they are in memory."""
        with self._lock:
            found = self._series.get(version)
            if found is not None:
                self._series.move_to_end(version)
            return found

    def put(self, version: tuple[str, str], series: TripSeries) -> None:
        """Keeps the samples, in place of the oldest ones if there is too much."""
        with self._lock:
            self._series[version] = series
            while len(self._series) > 1 and self._is_full():
                self._series.popitem(last=False)

    def clear(self) -> None:
        """Frees the memory."""
        with self._lock:
            self._series.clear()

    def _is_full(self) -> bool:
        return len(self._series) > MAX_CACHED_SERIES or sum(map(len, self._series.values())) > MAX_CACHED_SAMPLES
