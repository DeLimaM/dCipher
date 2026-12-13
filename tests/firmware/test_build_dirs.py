"""Each copy of the repository builds its firmware tests in its own directory: make only compares dates, and a shared
directory would run binaries built from another copy's sources."""

from __future__ import annotations

from pathlib import Path

from simbuild import SIM_BUILD, SIM_DIR, build_dir

HOST_DIR = SIM_DIR.parent / "host"


def test_another_copy_builds_elsewhere(tmp_path: Path) -> None:
    other = tmp_path / "copy" / "firmware" / "test" / "sim"
    other.mkdir(parents=True)
    elsewhere = build_dir(cwd=other)
    assert elsewhere != SIM_BUILD and elsewhere.parent == SIM_BUILD.parent
    assert build_dir(cwd=SIM_DIR) == SIM_BUILD


def test_host_and_sim_name_the_copy_alike(tmp_path: Path) -> None:
    host = build_dir(HOST_DIR)
    assert host.name == SIM_BUILD.name and host.parent.name == "firmware-host-tests"
    other = tmp_path / "copy" / "firmware" / "test" / "host"
    other.mkdir(parents=True)
    assert build_dir(HOST_DIR, cwd=other).name == build_dir(SIM_DIR, cwd=other).name != host.name
