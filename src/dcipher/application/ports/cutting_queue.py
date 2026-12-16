"""Port: the cutting that waits its turn."""

from collections.abc import Iterable
from typing import Protocol

from ...domain.dating.arrival import Arrival
from .written_piece import WrittenPiece


class CuttingQueue(Protocol):
    """Does the cutting later, in the order it was asked."""

    def cut(self, card: str, written: Iterable[WrittenPiece], arrival: Arrival) -> None:
        """Will cut what the archive just wrote."""

    def settle(self, now: float) -> None:
        """Will close the trips silent at `now`."""

    def stop(self) -> None:
        """Returns once everything asked so far is done."""
