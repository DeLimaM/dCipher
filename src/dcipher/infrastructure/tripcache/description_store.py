"""The descriptions of the complete trips, on disk."""

from ...domain.trip.silence import Silence
from ...domain.trip.trip_description import TripDescription
from .trip_cache import TripCache

KIND = "info"
NOT_OF_THE_FILE = ("raw_path", "stale_defs")  # they depend on the folder and the definitions: found again each time


class DescriptionStore:
    """Keeps the description of each trip file."""

    def __init__(self, cache: TripCache) -> None:
        self._cache = cache

    def find(self, file: str, key: str) -> TripDescription | None:
        """The description kept under this key."""
        stored = self._cache.get(file, KIND, key)
        if stored is None:
            return None
        silenced = [
            Silence(silence["kind"], silence["request"], silence["signal"], silence["from"], silence["to"])
            for silence in stored["silenced"]
        ]
        return TripDescription(**{**stored, "silenced": silenced})

    def save(self, file: str, key: str, description: TripDescription) -> None:
        """Keeps a description."""
        form = description.to_json()
        self._cache.put(file, KIND, key, {name: form[name] for name in form if name not in NOT_OF_THE_FILE})
