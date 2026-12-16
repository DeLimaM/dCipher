"""The firmware image published on the NAS."""

import os
import threading
from pathlib import Path

from ...domain.board.firmware_image import FirmwareImage
from .firmware_error import FirmwareError
from .firmware_parser import FirmwareParser


class FirmwareFile:
    """The published image, read again when it changes (date or size): publishing needs no restart.

    `firmware/publish.sh` puts it there already signed: the board checks the signature itself before switching
    (`firmware/main/ota.c`), the NAS only describes the file. Shared by the server's threads.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()
        self._seen: tuple[int, int] | None = None
        self._image: FirmwareImage | None = None
        self._error = ""

    def current(self) -> tuple[FirmwareImage | None, str]:
        """(image, "") ; (None, "") without a file ; (None, error) if the file is refused."""
        with self._lock:
            try:
                info = os.stat(self._path)
            except FileNotFoundError:
                self._seen, self._image, self._error = None, None, ""
                return None, ""
            stamp = (info.st_mtime_ns, info.st_size)
            if stamp != self._seen:
                self._seen = stamp
                self._read()
            return self._image, self._error

    def _read(self) -> None:
        self._image, self._error = None, ""
        try:
            self._image = FirmwareParser.parse(self._path.read_bytes())
        except FirmwareError as error:
            self._error = str(error)
        except OSError as error:
            self._error = type(error).__name__
        if self._error:
            print(f"ingest: firmware image refused: {self._error}", flush=True)
