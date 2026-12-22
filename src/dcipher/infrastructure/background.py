"""The work done beside the requests."""

import queue
import threading
from collections.abc import Callable, Iterable

from ..application.answers import PrepareAnswers
from ..application.reception import CutArchive, WrittenPiece
from ..domain.dating import Arrival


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


PREPARE_SECONDS = 60.0  # new or changed trips get their dashboard cache within this delay


class PreparingThread:
    """Keeps the dashboard's answers ready on disk: computing a long trip never holds up reception.

    The NAS dashboard reads the sessions folder read-only and cannot fill this cache itself.
    """

    def __init__(self, prepare: PrepareAnswers, log: Callable[[str], None], every: float = PREPARE_SECONDS) -> None:
        self._prepare = prepare
        self._every = every
        self._log = log
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="prepare", daemon=True)

    def start(self) -> None:
        """Starts the thread."""
        self._thread.start()

    def stop(self) -> None:
        """No further pass; the one under way ends with the process."""
        self._stop.set()

    def join(self) -> None:
        """Returns once the thread has ended."""
        self._thread.join()

    def _run(self) -> None:
        while True:
            try:
                self._prepare.execute()
            except Exception as exc:
                self._log(f"ingest: cannot prepare the dashboard cache: {exc}")
            if self._stop.wait(self._every):
                return
