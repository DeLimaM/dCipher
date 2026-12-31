"""Firmware image offered over the air: version read from the image, manifest, file read again when it changes."""

import hashlib
import os
import struct

import pytest

from dcipher.infrastructure.board.firmware import (
    APP_DESC_MAGIC,
    MAX_IMAGE_BYTES,
    FirmwareError,
    FirmwareFile,
    parse_firmware,
)


def image(version=b"auto-27-wican", size=4096, magic=0xE9, described=APP_DESC_MAGIC):
    """Shaped like an ESP-IDF application image: header, then esp_app_desc_t at the start of the first segment."""
    data = bytearray(size)
    data[0] = magic
    struct.pack_into("<I", data, 32, described)
    data[48 : 48 + len(version)] = version
    return bytes(data)


def test_version_and_manifest():
    data = image()
    read_back = parse_firmware(data)
    sha = hashlib.sha256(data).hexdigest()
    assert read_back.version == "auto-27-wican" and read_back.sha256 == sha and read_back.etag == sha[:24]
    assert read_back.manifest == f"dcipher-firmware 1\nversion auto-27-wican\nsize 4096\nsha256 {sha}\nend\n"


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (image(size=40), "out of bounds"),
        (image(size=MAX_IMAGE_BYTES + 1), "out of bounds"),
        (image(magic=0x00), "not an ESP32"),
        (image(described=0x12345678), "not an ESP32"),
        (image(version=b""), "refused"),
        (image(version=b"auto 27"), "refused"),
        (image(version=b"auto-\xe927"), "refused"),
    ],
)
def test_a_wrong_image_is_refused(data, message):
    with pytest.raises(FirmwareError, match=message):
        parse_firmware(data)


def test_a_file_is_read_again_when_it_changes(tmp_path, caplog):
    path = tmp_path / "dcipher.bin"
    file = FirmwareFile(path)
    assert file.current() == (None, "")
    path.write_bytes(image())
    assert file.current()[0].version == "auto-27-wican"
    path.write_bytes(image(version=b"auto-28-wican", size=8192))
    assert file.current()[0].version == "auto-28-wican"
    path.write_bytes(image(magic=0))
    os.utime(path, ns=(1, 1))
    assert file.current() == (None, "not an ESP32 application image")
    assert "firmware image refused" in caplog.text
    path.unlink()
    assert file.current() == (None, "")


def test_an_unreadable_file(tmp_path):
    path = tmp_path / "dcipher.bin"
    path.mkdir()  # read_bytes fails: IsADirectoryError
    assert FirmwareFile(path).current() == (None, "IsADirectoryError")
