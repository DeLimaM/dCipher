"""The firmware image offered to the board."""

import hashlib
import logging
import struct
from pathlib import Path

from ...domain.board.served import FirmwareImage
from ..files import WatchedFile

log = logging.getLogger("ingest")


class FirmwareError(ValueError):
    """File that is not an ESP32 application image."""


IMAGE_MAGIC = 0xE9
# esp_app_desc_t starts the first segment: after the image header (24 bytes) and the segment header (8 bytes).
APP_DESC_OFFSET = 32
APP_DESC_MAGIC = 0xABCD5432
VERSION_OFFSET, VERSION_SIZE = APP_DESC_OFFSET + 16, 32
MAX_IMAGE_BYTES = 0x200000  # one application slot of firmware/partitions.csv


def parse_firmware(data: bytes) -> FirmwareImage:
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


class FirmwareFile(WatchedFile[FirmwareImage]):
    """The published image: publishing needs no restart.

    `firmware/publish.sh` puts it there already signed: the board checks the signature itself before switching
    (`firmware/main/ota.c`), the NAS only describes the file.
    """

    def __init__(self, path: Path) -> None:
        super().__init__(path, parse_firmware, _log_refusal)


def _log_refusal(error: str) -> None:
    log.warning("firmware image refused: %s", error)
