"""The format of the ESP32 application images."""

import hashlib
import struct

from ...domain.board.firmware_image import FirmwareImage
from .firmware_error import FirmwareError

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
