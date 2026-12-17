"""Port: the captures of one card, cut into trips."""

from typing import Protocol

from ...domain.dating.arrival import Arrival
from .written_piece import WrittenPiece


class CaptureCutter(Protocol):
    """Cuts one card's captures into trips as they arrive.

    Its methods raise StorageError or OSError when the storage fails: the cutting is then in an unknown state.
    """

    def resume(self) -> None:
        """Takes the cutting up from what the archive holds."""

    def received(self, piece: WrittenPiece, arrival: Arrival) -> None:
        """Cuts what the archive just wrote."""

    def settle(self, now: float) -> None:
        """Closes the open trip if nothing has been received for long enough."""

    def close(self) -> None:
        """Lets go of the files of the open trip, as they are: another cutter takes over."""

    def session_ids(self) -> set[str]:
        """The trip being received, if any."""
