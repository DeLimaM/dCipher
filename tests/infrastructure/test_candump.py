"""Frames and events as text, in the format of `candump -l`."""

import io

from dcipher.domain.recording import TripEvent, TripFrame
from dcipher.infrastructure.candump import LogReader, event_line, frame_line, write_log

START = 1_730_000_000.123456


def test_the_lines_are_those_of_candump():
    assert frame_line(START, "vcan0", 0x7E0, bytes.fromhex("02010C")) == "(1730000000.123456) vcan0 7E0#02010C\n"
    assert frame_line(1.0, "can0", 0x18DAF110, b"\x01", extended=True) == "(1.000000) can0 18DAF110#01\n"
    assert frame_line(1.0, "can0", 0x123, b"", remote=True) == "(1.000000) can0 123#R\n"
    assert event_line(1.0, "miss", "two\nlines") == "# (1.000000) miss two lines\n"


def test_what_is_written_is_read_back(tmp_path):
    records = [
        (START, TripFrame(0, 0x186, bytes(8))),
        (START + 0.5, TripEvent(0, "poll_paused", "01000b0700")),
        (START + 1, TripFrame(0, 0x123, b"")),
        (START + 2, TripEvent(0, "bus_off", "")),
    ]
    out = io.StringIO()
    write_log(out, records, "can0")
    (tmp_path / "trip.log").write_text(out.getvalue())
    assert list(LogReader(tmp_path / "trip.log")) == records


def test_other_lines_are_skipped(tmp_path):
    path = tmp_path / "trip.log"
    lines = [
        "",
        "not a frame",
        "# a comment",
        "(1.0) vcan0 7E0#ABC",  # half a byte
        "(1.0) vcan0 7E0#" + "00" * 9,
        "(1.0) can0 7E8#R2",
        "(1.0) can0 18DAF110#01",  # 29 bits: nothing here reads them
        "# (2.000000) miss boost_mbar",
        "(3.000000) can0 7e8#0641",
        "(4.000000) can0 7E8#06",
    ]
    path.write_text("\n".join(lines))
    reader = LogReader(path)
    assert [ts for ts, _ in reader] == [2.0, 3.0, 4.0] and reader.start == 3.0
    assert list(reader)[1][1].data == b"\x06\x41"


def test_a_log_without_any_frame_starts_at_zero(tmp_path):
    path = tmp_path / "trip.log"
    path.write_text("# (2.000000) miss boost_mbar\n")
    assert LogReader(path).start == 0.0
