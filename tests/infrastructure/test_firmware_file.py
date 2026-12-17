"""Firmware image offered over the air: version read from the image, manifest, file read again when it changes."""

import hashlib
import os
import struct

import pytest

from dcipher.infrastructure.board.firmware_error import FirmwareError
from dcipher.infrastructure.board.firmware_file import FirmwareFile
from dcipher.infrastructure.board.firmware_parser import APP_DESC_MAGIC, MAX_IMAGE_BYTES, FirmwareParser


def image(version=b"auto-27-wican", size=4096, magic=0xE9, desc=APP_DESC_MAGIC):
    """Shaped like an ESP-IDF application image: header, then esp_app_desc_t at the start of the first segment."""
    data = bytearray(size)
    data[0] = magic
    struct.pack_into("<I", data, 32, desc)
    data[48 : 48 + len(version)] = version
    return bytes(data)


def test_version_et_manifeste():
    donnees = image()
    lu = FirmwareParser.parse(donnees)
    sha = hashlib.sha256(donnees).hexdigest()
    assert lu.version == "auto-27-wican" and lu.sha256 == sha and lu.etag == sha[:24]
    assert lu.manifest == f"dcipher-firmware 1\nversion auto-27-wican\nsize 4096\nsha256 {sha}\nend\n"


@pytest.mark.parametrize(
    ("donnees", "message"),
    [
        (image(size=40), "out of bounds"),
        (image(size=MAX_IMAGE_BYTES + 1), "out of bounds"),
        (image(magic=0x00), "not an ESP32"),
        (image(desc=0x12345678), "not an ESP32"),
        (image(version=b""), "refused"),
        (image(version=b"auto 27"), "refused"),
        (image(version=b"auto-\xe927"), "refused"),
    ],
)
def test_image_refusee(donnees, message):
    with pytest.raises(FirmwareError, match=message):
        FirmwareParser.parse(donnees)


def test_fichier_relu_quand_il_change(tmp_path, capsys):
    chemin = tmp_path / "dcipher.bin"
    fichier = FirmwareFile(chemin)
    assert fichier.current() == (None, "")
    chemin.write_bytes(image())
    assert fichier.current()[0].version == "auto-27-wican"
    chemin.write_bytes(image(version=b"auto-28-wican", size=8192))
    assert fichier.current()[0].version == "auto-28-wican"
    chemin.write_bytes(image(magic=0))
    os.utime(chemin, ns=(1, 1))
    assert fichier.current() == (None, "not an ESP32 application image")
    assert "firmware image refused" in capsys.readouterr().out
    chemin.unlink()
    assert fichier.current() == (None, "")


def test_fichier_illisible(tmp_path):
    chemin = tmp_path / "dcipher.bin"
    chemin.mkdir()  # read_bytes fails: IsADirectoryError
    assert FirmwareFile(chemin).current() == (None, "IsADirectoryError")
