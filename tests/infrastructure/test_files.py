"""Files replaced whole, files of JSON lines."""

import os

import pytest

from dcipher.infrastructure.files.atomic_file import AtomicFile
from dcipher.infrastructure.files.json_lines_file import JsonLinesFile


def test_a_failed_write_leaves_the_old_content(tmp_path, monkeypatch):
    path = tmp_path / "device.json"
    AtomicFile(path).write(b"old")

    def full_disk(_):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "fsync", full_disk)
    with pytest.raises(OSError, match="No space"):
        AtomicFile(path).write(b"new")
    assert path.read_bytes() == b"old"


def test_json_lines(tmp_path):
    file = JsonLinesFile(tmp_path / "x.jsonl")
    assert file.read() == []
    file.add({"ssid": "Martin’s iPhone"})
    file.add({"b": 2})
    assert file.path.read_text(encoding="utf-8") == '{"ssid": "Martin’s iPhone"}\n{"b": 2}\n'
    with file.path.open("a") as text:
        text.write("{damaged\n[1]\n")
    assert file.read() == [{"ssid": "Martin’s iPhone"}, {"b": 2}]
    assert file.read_end(10_000) == file.read()
    file.replace([{"c": 3}])
    assert file.read() == [{"c": 3}]


def test_end_of_json_lines(tmp_path):
    file = JsonLinesFile(tmp_path / "x.jsonl")
    assert file.read_end(20) == []
    for n in range(5):
        file.add({"n": n})  # 9 bytes a line
    assert file.read_end(20) == [{"n": 3}, {"n": 4}]
