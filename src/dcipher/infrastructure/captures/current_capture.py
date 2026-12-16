"""The capture being received."""

from collections.abc import Iterator
from copy import deepcopy

from ...domain.trip.trip_event import TripEvent
from ...domain.trip.trip_frame import TripFrame
from ..tripformat.trip_stream import TripStream
from .capture_meta import CaptureMeta


class CurrentCapture:
    """A capture read as it arrives, its records dated."""

    def __init__(self, name: str, meta: CaptureMeta) -> None:
        self.name = name
        self.meta = meta
        self._stream = TripStream()

    def feed(self, data: bytes) -> Iterator[tuple[float, TripFrame | TripEvent]]:
        """The records completed by `data`, each with its time."""
        for record in self._stream.feed(data):
            yield self.meta.start + record.ms / 1000, record

    def first_frame_in(self, data: bytes) -> float | None:
        """Time of the first frame `data` would complete, None without any; nothing is consumed."""
        records = deepcopy(self._stream).feed(data)
        return next((self.meta.start + r.ms / 1000 for r in records if isinstance(r, TripFrame)), None)
