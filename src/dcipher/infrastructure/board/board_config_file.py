"""The settings file kept with the NAS secrets, outside git."""

import os
import threading
from pathlib import Path

from ...domain.board.board_config import BoardConfig
from .board_config_error import BoardConfigError
from .board_config_writer import BoardConfigWriter
from .board_env_parser import BoardEnvParser


class BoardConfigFile:
    """The settings file, read again when it changes (date or size): no restart needed on the NAS. Shared by the
    server's threads."""

    def __init__(self, path: Path | None, secret: bytes = b"") -> None:
        self._path = path
        self._writer = BoardConfigWriter(secret)
        self._lock = threading.Lock()
        self._seen: tuple[int, int] | None = None
        self._config: BoardConfig | None = None
        self._error = ""

    def current(self) -> tuple[BoardConfig | None, str]:
        """(settings, "") ; (None, "") without a file ; (None, error) if the file is refused."""
        if self._path is None:
            return None, ""
        with self._lock:
            try:
                info = os.stat(self._path)
            except FileNotFoundError:
                self._seen, self._config, self._error = None, None, ""
                return None, ""
            stamp = (info.st_mtime_ns, info.st_size)
            if stamp != self._seen:
                self._seen = stamp
                self._read(self._path)
            return self._config, self._error

    def _read(self, path: Path) -> None:
        self._config, self._error = None, ""
        try:
            self._config = self._writer.write(BoardEnvParser.parse(path.read_text(encoding="utf-8")))
        except BoardConfigError as error:
            self._error = str(error)
        except (OSError, UnicodeDecodeError) as error:
            self._error = type(error).__name__
        if self._error:
            print(f"ingest: board settings refused, the board keeps its own: {self._error}", flush=True)
