"""The work done beside the requests."""

import logging
import threading
import time
from collections.abc import Callable

from ..application.trips import ArchiveToTrips, TripLibrary, TripMaker

log = logging.getLogger("ingest")

SILENCE_S = 150.0  # nothing received for this long: the board has left, or lost its power, without a last status
RETRY_S = 300.0  # before a work that failed is tried again


class BackgroundTrips:
    """Makes the trips on its own thread, one work at a time: a long trip takes a minute, the board does not wait.

    First the trips of the cards that sent something, once their upload is over; then, one by one, the files that
    are not current, newest first; last the All trips page. Every work can be interrupted: at the next start, it is
    done again.
    """

    def __init__(
        self,
        cards: list[str],
        archive: ArchiveToTrips,
        library: TripLibrary,
        maker: TripMaker,
        make_overview: Callable[[], None],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._archive = archive
        self._library = library
        self._maker = maker
        self._make_overview = make_overview
        self._clock = clock
        self._due = dict.fromkeys(cards, 0.0)  # when to cut the archive of each card; at the start, all of them
        self._failed: dict[str, float] = {}  # trips whose file could not be made, and when to try again
        self._changed = threading.Condition()
        self._stopping = False
        self._thread = threading.Thread(target=self._run, name="trips", daemon=True)

    def start(self) -> None:
        """Starts the thread."""
        self._thread.start()

    def expect(self, card: str) -> None:
        """More of the archive of this card has arrived: its trips are to be brought up to date."""
        with self._changed:
            self._due[card] = self._clock() + SILENCE_S
            self._changed.notify()

    def upload_over(self) -> None:
        """The board has nothing more to send: no need to wait for its silence."""
        with self._changed:
            self._due = {card: min(due, self._clock()) for card, due in self._due.items()}
            self._changed.notify()

    def stop(self) -> None:
        """Returns once the work under way is done."""
        with self._changed:
            self._stopping = True
            self._changed.notify()
        self._thread.join()

    def work(self) -> bool:
        """Does one work; False if there is none."""
        now = self._clock()
        with self._changed:
            card = next((card for card, due in self._due.items() if due <= now), None)
            if card is not None:
                del self._due[card]
        if card is not None:
            if not self._succeeds(f"trips of card {card}", lambda: self._archive.run(card)):
                with self._changed:
                    self._due.setdefault(card, now + RETRY_S)
            return True
        trip_id = next((name for name in self._library.to_make() if self._failed.get(name, now) <= now), None)
        if trip_id is None:
            self._succeeds("All trips page", self._make_overview)
            return False
        if self._succeeds(f"trip {trip_id}", lambda: self._maker.make(trip_id, self._library.recording(trip_id))):
            self._failed.pop(trip_id, None)
        else:
            self._failed[trip_id] = now + RETRY_S
        return True

    def _succeeds(self, name: str, work: Callable[[], object]) -> bool:
        try:
            work()
        except Exception:  # full disk, damaged file: the thread goes on with the rest
            log.exception("%s not made", name)
            return False
        return True

    def _run(self) -> None:
        while not self._stopping:
            if not self.work():
                self._wait()

    def _wait(self) -> None:
        with self._changed:
            if not self._stopping:
                next_due = min([*self._due.values(), *self._failed.values()], default=self._clock() + SILENCE_S)
                self._changed.wait(max(next_due - self._clock(), 0.0))
