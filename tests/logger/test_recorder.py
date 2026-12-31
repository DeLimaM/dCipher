"""What goes over the bus, written to a log."""

import can
import pytest

from dcipher.domain.signals.decoder import Event
from dcipher.infrastructure.candump import LogReader
from dcipher.logger.recorder import Recorder


def message(ts, can_id, data=b"", **flags):
    return can.Message(timestamp=ts, arbitration_id=can_id, data=data, **{"is_extended_id": False, **flags})


def test_frames_and_events_go_to_the_log_as_they_come(tmp_path, capsys):
    recorder = Recorder(tmp_path / "trip.log", "vcan0")
    recorder.on_message_received(message(1.0, 0x7E0, bytes.fromhex("02010C")))
    recorder.on_message_received(message(1.1, 0x18DAF110, b"\x01", is_extended_id=True))
    recorder.on_message_received(message(1.2, 0x7E8, is_remote_frame=True))
    recorder.on_message_received(message(1.3, 0x20000080, is_error_frame=True))
    recorder.add_event(Event(1.4, "miss", "boost_mbar"))
    recorder.flush()
    assert recorder.path.read_text().splitlines() == [
        "(1.000000) vcan0 7E0#02010C",
        "(1.100000) vcan0 18DAF110#01",
        "(1.200000) vcan0 7E8#R",
        "# (1.300000) error_frame 20000080",
        "# (1.400000) miss boost_mbar",
    ]
    recorder.close()
    recorder.print_counts()
    assert capsys.readouterr().out == "frames: 3  error frames: 1\n"
    assert [ts for ts, _ in LogReader(recorder.path)] == [1.0, 1.3, 1.4]


def test_a_recording_is_never_written_over(tmp_path):
    (tmp_path / "trip.log").write_text("kept")
    with pytest.raises(FileExistsError):
        Recorder(tmp_path / "trip.log", "vcan0")
