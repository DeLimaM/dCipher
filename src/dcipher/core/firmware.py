"""Firmware image offered to the board over the air: `<data>/firmware/dcipher.bin`, served by `GET /api/firmware`.

`firmware/publish.sh` puts it there already signed: the board checks the signature itself before switching
(`firmware/main/ota.c`), the NAS only describes the file. Manifest format: `firmware/components/tripcore/include/
tripota.h`. The file is read again when it changes (date or size): publishing needs no restart.
"""

from __future__ import annotations

import hashlib
import os
import struct
import threading
from dataclasses import dataclass
from pathlib import Path

IMAGE_NAME = "dcipher.bin"
IMAGE_MAGIC = 0xE9
# esp_app_desc_t starts the first segment: after the image header (24 bytes) and the segment header (8 bytes).
APP_DESC_OFFSET = 32
APP_DESC_MAGIC = 0xABCD5432
VERSION_OFFSET, VERSION_SIZE = APP_DESC_OFFSET + 16, 32
MAX_IMAGE_BYTES = 0x200000  # one application slot of firmware/partitions.csv


class FirmwareError(ValueError):
    """File that is not an ESP32 application image."""


@dataclass(frozen=True)
class FirmwareImage:
    """A firmware image, its version and SHA-256."""

    version: str
    data: bytes
    sha256: str

    @property
    def manifest(self) -> str:
        """Text read by the board (tripota.h)."""
        return f"dcipher-firmware 1\nversion {self.version}\nsize {len(self.data)}\nsha256 {self.sha256}\nend\n"

    @property
    def etag(self) -> str:
        """HTTP etag: start of the SHA-256."""
        return self.sha256[:24]


def parse_image(data: bytes) -> FirmwareImage:
    """The image and the version written in its application descriptor."""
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
    """The published image, read again when it changes. Shared by the server's threads."""

    def __init__(self, path: Path | None) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._seen: tuple[int, int] | None = None
        self._image: FirmwareImage | None = None
        self._error = ""

    def current(self) -> tuple[FirmwareImage | None, str]:
        """(image, "") ; (None, "") without a file ; (None, error) if the file is refused."""
        if self.path is None:
            return None, ""
        with self._lock:
            try:
                info = os.stat(self.path)
            except FileNotFoundError:
                self._seen, self._image, self._error = None, None, ""
                return None, ""
            stamp = (info.st_mtime_ns, info.st_size)
            if stamp != self._seen:
                self._seen = stamp
                try:
                    self._image, self._error = parse_image(self.path.read_bytes()), ""
                except (FirmwareError, OSError) as exc:
                    self._image, self._error = None, str(exc) if isinstance(exc, FirmwareError) else type(exc).__name__
                    print(f"ingest: firmware image refused: {self._error}", flush=True)
            return self._image, self._error
