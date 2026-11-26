"""medianav/vm/micom.py: frames of the MICOM link, capture decoding, table of the machine's MICOM responder."""

import importlib.util
from pathlib import Path

import pytest

MICOM = Path(__file__).resolve().parents[1] / "vm" / "micom.py"


def _load():
    spec = importlib.util.spec_from_file_location("micom", MICOM)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


micom = _load()
Frame = micom.Frame

# Frames captured on UART1 while MicomManager.exe ran in the virtual unit: heartbeat, boot poll, DTC table write.
HEARTBEAT = bytes.fromhex("aa11ff0044")
BOOT_POLL = bytes.fromhex("aa110000bb")
DTC = bytes.fromhex("aad6292d2b" + "00" * 30 + "1010101010" + "00000000" + "1010101010" + "53")


def test_encode_matches_captured_frames():
    assert micom.encode(Frame(1, 1, 0xFF)) == HEARTBEAT
    assert micom.encode(Frame(1, 1, 0)) == BOOT_POLL
    table = bytes(27) + b"\x10" * 5 + bytes(4) + b"\x10" * 5
    assert micom.encode(Frame(13, 6, 0x29, (0x2B).to_bytes(4, "little") + table)) == DTC


def test_encode_rejects_out_of_range_fields():
    with pytest.raises(ValueError):
        micom.encode(Frame(16, 1, 0))
    with pytest.raises(ValueError):
        micom.encode(Frame(1, 1, 0, bytes(256)))


def test_decode_splits_frames_acks_and_junk():
    stream = HEARTBEAT + b"\xa6" + b"\x00\x01" + BOOT_POLL + DTC
    kinds = [kind for kind, _ in micom.decode(stream)]
    assert kinds == ["frame", "ack", "junk", "frame", "frame"]
    dtc = micom.decode(DTC)[0][1]
    assert (dtc.manager, dtc.group, dtc.command, dtc.item) == (13, 6, 0x29, 0x2B)
    assert str(dtc).startswith("mgr=13 grp=6 cmd=0x29 item=0x2B [00 00")


def test_decode_reports_bad_xor_and_cut_frames():
    assert micom.decode(HEARTBEAT[:-1] + b"\x00") == [("bad", Frame(1, 1, 0xFF))]
    assert micom.decode(DTC[:10]) == [("cut", DTC[:10])]
    assert micom.decode(b"\xaa\x11") == [("cut", b"\xaa\x11")]


def test_frame_text_without_item():
    assert str(Frame(5, 1, 0x40, b"\x00\x14")) == "mgr=5 grp=1 cmd=0x40 [00 14]"
    assert Frame(5, 1, 0x40, b"\x00\x14").item is None
    assert str(Frame(1, 5, 1, (8).to_bytes(4, "little"))) == "mgr=1 grp=5 cmd=0x01 item=0x8"


def test_table_round_trip(tmp_path):
    path = tmp_path / "micom.txt"
    items = {(1, 8): b"\x01", (13, 0x1F): bytes(range(19)), (2, 0x20): b""}
    micom.write_table(path, items, boot_flags=0x14, comments=["made by the test"])
    text = path.read_text()
    assert text.startswith("# made by the test\nboot 0014\n")
    assert "item 2 0x20 -\n" in text
    assert micom.read_table(path) == (items, 0x14)


@pytest.mark.parametrize(
    "line", ["boot 10000", "item 16 0x01 00", "item 1 0x01 0", "item 1 0x01 zz", "item 1 0x01", "other 1"]
)
def test_table_rejects_bad_lines(tmp_path, line):
    path = tmp_path / "micom.txt"
    path.write_text(f"# ok\n{line}\n")
    with pytest.raises(ValueError, match=":2:"):
        micom.read_table(path)


def test_decode_command_line(tmp_path, capsys):
    capture = tmp_path / "uart1.bin"
    capture.write_bytes(HEARTBEAT + b"\xa6" + HEARTBEAT[:-1] + b"\x00" + b"\x01" + DTC[:6])
    assert micom.main(["decode", str(capture)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "mgr=1 grp=1 cmd=0xFF",
        "ack",
        "bad XOR: mgr=1 grp=1 cmd=0xFF",
        "junk: 01",
        "cut: aa d6 29 2d 2b 00",
    ]
