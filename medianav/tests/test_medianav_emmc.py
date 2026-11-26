"""medianav/vm/make_emmc.py: raw eMMC image with an MBR and four FAT32 volumes filled from a folder."""

import importlib.util
import itertools
import os
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

MAKE_EMMC = Path(__file__).resolve().parents[1] / "vm" / "make_emmc.py"
TOOLS = all(shutil.which(tool) for tool in ("sfdisk", "mkfs.fat", "mcopy", "mtype"))
SMALL = [33, 34, 35, 36]


def _load():
    spec = importlib.util.spec_from_file_location("make_emmc", MAKE_EMMC)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


make_emmc = _load()


def mtype(image, start, path):
    """Contents of a file of the volume that starts at sector start."""
    env = dict(os.environ, MTOOLS_SKIP_CHECK="1")
    result = subprocess.run(
        ["mtype", "-i", f"{image}@@{start * 512}", f"::/{path}"], capture_output=True, check=True, env=env
    )
    return result.stdout


def test_layout_aligns_the_first_volume_on_one_mib_and_packs_the_others():
    parts, total = make_emmc.layout(SMALL)
    assert parts[0] == (2048, 33 * 2048)
    for (start, count), (next_start, _) in itertools.pairwise(parts):
        assert next_start == start + count
    assert total == parts[-1][0] + parts[-1][1]


def test_run_reports_what_the_tool_printed():
    with pytest.raises(RuntimeError, match="sh failed: boom"):
        make_emmc.run(["sh", "-c", "echo boom >&2; exit 3"])


@pytest.mark.skipif(not TOOLS, reason="sfdisk, mkfs.fat or mtools missing")
def test_build_writes_the_partition_table_and_fills_each_volume(tmp_path):
    source, image = tmp_path / "unit", tmp_path / "out" / "emmc.img"
    (source / "Storage Card" / "System").mkdir(parents=True)
    (source / "Storage Card" / "System" / "AppMain.exe").write_bytes(b"MZ main")
    (source / "Storage Card" / "NK.BIN").write_bytes(b"kernel")
    (source / "Storage Card2").mkdir()  # empty folder: formatted, nothing copied
    (source / "Storage Card4" / "NNG").mkdir(parents=True)
    (source / "Storage Card4" / "NNG" / "nngnavi.exe").write_bytes(b"navi")

    parts = make_emmc.build(source, image, SMALL)

    data = image.read_bytes()
    assert len(data) == make_emmc.layout(SMALL)[1] * 512
    assert data[510:512] == b"\x55\xaa"
    for index, (start, count) in enumerate(parts):
        entry = data[446 + 16 * index : 462 + 16 * index]
        assert entry[4] == 0x0C  # FAT32 with LBA
        assert struct.unpack_from("<II", entry, 8) == (start, count)
        assert data[start * 512 + 82 : start * 512 + 90] == b"FAT32   "
    assert mtype(image, parts[0][0], "System/AppMain.exe") == b"MZ main"
    assert mtype(image, parts[0][0], "NK.BIN") == b"kernel"
    assert mtype(image, parts[3][0], "NNG/nngnavi.exe") == b"navi"


@pytest.mark.skipif(not TOOLS, reason="sfdisk, mkfs.fat or mtools missing")
def test_main_prints_each_volume_and_its_sectors(tmp_path, capsys):
    image = tmp_path / "emmc.img"
    assert make_emmc.main([str(tmp_path / "missing"), str(image), "--sizes", "33,33,33,33"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "Storage Card: sectors 2048-69631"
    assert lines[3].startswith("Storage Card4: sectors ")


@pytest.mark.parametrize("sizes", ["33,33,33", "33,33,33,32"])
def test_main_rejects_other_than_four_fat32_sizes(tmp_path, sizes):
    with pytest.raises(SystemExit):
        make_emmc.main([str(tmp_path), str(tmp_path / "emmc.img"), "--sizes", sizes])
    assert not (tmp_path / "emmc.img").exists()
