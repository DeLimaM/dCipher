"""The firmware image offered to the board."""

import hashlib
import os
import struct
import threading
from pathlib import Path

from ...domain.board.served import FirmwareImage


class FirmwareError(ValueError):
    """File that is not an ESP32 application image."""


IMAGE_MAGIC = 0xE9
# esp_app_desc_t starts the first segment: after the image header (24 bytes) and the segment header (8 bytes).
APP_DESC_OFFSET = 32
APP_DESC_MAGIC = 0xABCD5432
VERSION_OFFSET, VERSION_SIZE = APP_DESC_OFFSET + 16, 32
MAX_IMAGE_BYTES = 0x200000  # one application slot of firmware/partitions.csv


class FirmwareParser:
    """Checks an image, and reads the version written in its application descriptor."""

    @staticmethod
    def parse(data: bytes) -> FirmwareImage:
        """The image; FirmwareError if it is not one."""
        if not APP_DESC_OFFSET + VERSION_SIZE + 16 <= len(data) <= MAX_IMAGE_BYTES:
            raise FirmwareError(f"size {len(data)} out of bounds")
        if data[0] != IMAGE_MAGIC or struct.unpack_from("<I", data, APP_DESC_OFFSET)[0] != APP_DESC_MAGIC:
            raise FirmwareError("not an ESP32 application image")
        raw = data[VERSION_OFFSET : VERSION_OFFSET + VERSION_SIZE].split(b"\0", 1)[0]
        version = raw.decode("ascii", "replace")
        if not raw or not all(0x21 <= b <= 0x7E for b in raw):
            raise FirmwareError(f"version {version!r} refused")
        return FirmwareImage(version, data, hashlib.sha256(data).hexdigest())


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
