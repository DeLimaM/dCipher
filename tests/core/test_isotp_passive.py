from conftest import segment

from dcipher.core.isotp_passive import PassiveIsoTp


def test_single_and_multi_frame():
    r = PassiveIsoTp([0x7E8])
    assert r.feed(0x7E8, segment(b"\x41\x0c\x1a\xf8")[0]) == b"\x41\x0c\x1a\xf8"
    msg = bytes([0x49, 0x02, 0x01]) + b"A" * 17
    frames = segment(msg)
    assert len(frames) == 3
    assert [r.feed(0x7E8, f) for f in frames] == [None, None, msg]


def test_long_message_sequence_wraps():
    r = PassiveIsoTp([0x7E8])
    msg = bytes(range(256)) * 1  # 256 bytes → more than 16 consecutive frames
    out = [r.feed(0x7E8, f) for f in segment(msg)]
    assert out[-1] == msg and all(o is None for o in out[:-1])


def test_ignored_and_errors():
    r = PassiveIsoTp([0x7E8])
    assert r.feed(0x7E0, segment(b"\x01\x0c")[0]) is None  # other ID
    assert r.feed(0x7E8, b"") is None
    assert r.feed(0x7E8, bytes([0x30, 0, 0])) is None  # flow control
    assert r.feed(0x7E8, bytes([0x21, 1, 2])) is None  # orphan consecutive frame
    assert r.feed(0x7E8, bytes([0x00, 1])) is None  # SF zero length
    assert r.feed(0x7E8, bytes([0x05, 1, 2])) is None  # SF length > data
    assert r.feed(0x7E8, bytes([0x10, 20, 1, 2])) is None  # FF too short
    assert r.feed(0x7E8, bytes([0x10, 5, 1, 2, 3, 4, 5, 6])) is None  # FF length < 8
    frames = segment(bytes(30))
    r.feed(0x7E8, frames[0])
    assert r.feed(0x7E8, frames[2]) is None  # skipped sequence number
    assert r.feed(0x7E8, frames[1]) is None  # message abandoned
    assert r.errors == 5
    assert r.feed(0x7E8, bytes([0x40])) is None  # unknown PCI type
