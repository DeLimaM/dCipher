"""Action: cut what the archive holds into trips."""

import contextlib
from collections.abc import Callable, Iterable, Iterator

from ...domain.dating.arrival import Arrival
from ..ports.capture_cutter import CaptureCutter
from ..ports.storage_error import StorageError
from ..ports.written_piece import WrittenPiece

RETRY_SECONDS = 300.0  # before a failed cutting is taken up again


class CutArchive:
    """Cuts each card's captures into trips.

    A failure that is not the capture's fault (full disk, memory) leaves the card's cutting in an unknown state: it is
    put aside, then taken up again from the archive, which holds everything.
    """

    def __init__(self, open_cutter: Callable[[str], CaptureCutter]) -> None:
        self._open_cutter = open_cutter
        self._cutters: dict[str, CaptureCutter] = {}
        self._failed: dict[str, float] = {}  # cards whose cutting failed, and when

    def resume(self, cards: Iterable[str]) -> None:
        """After a restart of the service: takes up the cutting of these cards."""
        for card in sorted(cards):
            self.cutter(card).resume()

    def execute(self, card: str, written: Iterable[WrittenPiece], arrival: Arrival) -> None:
        """Cuts what the archive just wrote.

        Can last as long as decoding a whole trip, or rewriting a reopened one: to call after acknowledging the board.
        After a failure, nothing to do here: `settle` takes the cutting up again from the archive, which has this chunk.
        """
        if card in self._failed:
            return
        with self._watched(card, arrival.now):
            cutter = self.cutter(card)
            for piece in written:
                cutter.received(piece, arrival)

    def settle(self, now: float) -> None:
        """To call regularly: the board may have lost power without saying anything."""
        for card in sorted({*self._cutters, *self._failed}):
            if card in self._failed:
                if now - self._failed[card] < RETRY_SECONDS:
                    continue
                self._recover(card, now)
            with self._watched(card, now):
                self._cutters[card].settle(now)

    def open_trips(self) -> set[str]:
        """The trips being received: they will still change."""
        # A copy: the cutting thread may add a card meanwhile.
        return set().union(*(cutter.session_ids() for cutter in list(self._cutters.values())))

    def cutter(self, card: str) -> CaptureCutter:
        """The cutter of this card, opened on first use."""
        if card not in self._cutters:
            self._cutters[card] = self._open_cutter(card)
        return self._cutters[card]

    @contextlib.contextmanager
    def _watched(self, card: str, now: float) -> Iterator[None]:
        try:
            yield
        except (StorageError, OSError, MemoryError):
            self._failed[card] = now
            raise

    def _recover(self, card: str, now: float) -> None:
        """The card's cutting starts again from the archive, as after a restart of the service."""
        with self._watched(card, now):
            if (stale := self._cutters.pop(card, None)) is not None:
                stale.close()
            self.cutter(card).resume()
        del self._failed[card]
        print(f"ingest: cutting of {card} taken up again from the archive", flush=True)
