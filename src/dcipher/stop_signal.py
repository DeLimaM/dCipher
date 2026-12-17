"""Clean shutdown of the commands that run until they are stopped."""

import signal
import threading


def stop_on_signals(stop: threading.Event) -> None:
    """SIGINT and SIGTERM set `stop` instead of interrupting."""

    def handler(_signum: int, _frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGINT, handler)
    signal.signal(signal.SIGTERM, handler)
