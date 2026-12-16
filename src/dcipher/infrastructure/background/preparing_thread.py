"""The preparation of the dashboard's answers, beside the requests."""

import threading
from collections.abc import Callable

from ...application.trips.prepare_answers import PrepareAnswers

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
