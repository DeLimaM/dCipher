"""What all commands share: default locations, error to display, clean shutdown."""

from __future__ import annotations

import os
import signal
import threading
from pathlib import Path

DEFAULT_DEFS = Path(__file__).resolve().parents[3] / "definitions.yaml"


DEFAULT_OUT = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "voiture-ecu/sessions"


class CliError(Exception):
    """Error reported to the user by a command, without a traceback."""

    pass


def stop_on_signals(stop: threading.Event) -> None:
    """SIGINT and SIGTERM set `stop` instead of interrupting."""

    def handler(_signum: int, _frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGINT, handler)
    signal.signal(signal.SIGTERM, handler)
