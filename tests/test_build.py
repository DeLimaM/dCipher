"""Build identifier reported by /api/health, written by the deployment."""

import pytest

import dcipher


@pytest.fixture
def build_file(tmp_path, monkeypatch):
    path = tmp_path / "BUILD"
    monkeypatch.setattr(dcipher, "BUILD_FILE", path)
    return path


def test_working_copy_is_dev(build_file):
    assert dcipher.build_id() == "dev"


def test_deployed_build(build_file):
    build_file.write_text("5adbac1-dirty\n")
    assert dcipher.build_id() == "5adbac1-dirty"


def test_empty_file_is_dev(build_file):
    build_file.write_text("\n")
    assert dcipher.build_id() == "dev"
