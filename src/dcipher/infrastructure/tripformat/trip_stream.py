"""A recording received in chunks."""

from ...domain.trip.trip import Trip
from ...domain.trip.trip_event import TripEvent
from ...domain.trip.trip_frame import TripFrame
from .trip_parser import HEADER, TripParser


class TripStream:
    """The board's format received in chunks: a record straddling two chunks waits for the next one."""

    def __init__(self) -> None:
        self.trip: Trip | None = None
        self._pending = bytearray()
        self._ms = 0

    def feed(self, chunk: bytes) -> list[TripFrame | TripEvent]:
        """Records completed by `chunk`."""
        self._pending += chunk
        if self.trip is None:
            if len(self._pending) < HEADER.size:
                return []
            self.trip = TripParser.header(self._pending)
            del self._pending[: HEADER.size]
        body, pos, records = bytes(self._pending), 0, []
        try:
            while pos < len(body):
                pos, self._ms, record = TripParser.record(body, pos, self._ms)
                records.append(record)
        except IndexError:
            pass  # the rest arrives with the next chunk
        del self._pending[:pos]
        return records

    @property
    def pending(self) -> int:
        """Bytes of a record started but not complete yet."""
        return len(self._pending)
