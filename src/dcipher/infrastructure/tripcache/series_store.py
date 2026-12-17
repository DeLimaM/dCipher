"""The samples of the long trips, on disk."""

from array import array

from ...domain.analysis.trip_series import Samples
from ...domain.trip.trip_description import TripDescription
from .trip_cache import TripCache

KIND = "series"


class SeriesStore:
    """Keeps samples as plain numbers: read back several times faster than from a database."""

    def __init__(self, cache: TripCache) -> None:
        self._cache = cache

    def has(self, trip: TripDescription) -> bool:
        """Whether the samples of this version of the trip are kept."""
        return self._cache.has_bytes(trip.file, KIND, trip.stamp)

    def find(self, trip: TripDescription) -> Samples | None:
        """The samples of this version of the trip, if they were kept."""
        found = self._cache.get_bytes(trip.file, KIND, trip.stamp)
        if found is None:
            return None
        lengths, payload = found
        values = array("d")
        values.frombytes(payload)
        samples: Samples = {}
        at = 0
        for name, count in lengths:
            samples[name] = (values[at : at + count].tolist(), values[at + count : at + 2 * count].tolist())
            at += 2 * count
        return samples

    def save(self, trip: TripDescription, samples: Samples) -> bool:
        """Keeps the samples. False if it could not."""
        values = array("d")
        for ts, vs in samples.values():
            values.extend(ts)
            values.extend(vs)
        lengths = [(name, len(ts)) for name, (ts, _) in samples.items()]
        return self._cache.put_bytes(trip.file, KIND, trip.stamp, lengths, values.tobytes())
