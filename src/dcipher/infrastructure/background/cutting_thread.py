"""The cutting of the archive, beside the requests."""

import queue
import threading
from collections.abc import Callable, Iterable

from ...application.ports.written_piece import WrittenPiece
from ...application.reception.cut_archive import CutArchive
from ...domain.dating.arrival import Arrival


class CuttingThread:
    """Cuts the stored archive into trips on its own thread, in arrival order, and closes the silent trips there.

    Cutting can decode a whole trip, or rewrite a reopened one, for a minute or more: done in the request, it would hold
    the board's acknowledgement past its timeout. One thread: chunks of a capture are cut in order, and `settle` sees
    them in the order they arrived. What is still waiting at a restart is cut again from the archive
    (`CutArchive.resume`).
    """

    def __init__(self, cutting: CutArchive, log: Callable[[str], None]) -> None:
        self._cutting = cutting
        self._log = log
        self._queue: queue.Queue[Callable[[], None] | None] = queue.Queue()
        self._settle_waiting = threading.Event()
        self._thread = threading.Thread(target=self._run, name="cutting", daemon=True)
        self._thread.start()

    def cut(self, card: str, written: Iterable[WrittenPiece], arrival: Arrival) -> None:
        """What the archive just wrote, to cut."""
        self._queue.put(lambda: self._cutting.execute(card, written, arrival))

    def settle(self, now: float) -> None:
        """Closes the trips silent at `now`, once the chunks received before are cut."""
        if self._settle_waiting.is_set():
            return  # one is already waiting behind the cutting: it covers this one
        self._settle_waiting.set()
        self._queue.put(lambda: self._settle(now))

    def join(self) -> None:
        """Returns once everything queued so far is done."""
        self._queue.join()

    def stop(self) -> None:
        """Ends the thread after what is already queued."""
        self._queue.put(None)
        self._thread.join()

    def _settle(self, now: float) -> None:
        self._settle_waiting.clear()
        self._cutting.settle(now)

    def _run(self) -> None:
        while (task := self._queue.get()) is not None:
            try:
                task()
            except Exception as exc:  # the thread must survive: otherwise the archive grows without any trip
                self._log(f"ingest: cannot cut the archive: {exc!r}")
            finally:
                self._queue.task_done()
        self._queue.task_done()
