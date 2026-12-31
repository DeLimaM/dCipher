"""The head unit's journal read back from the events of a recording."""

import pytest

from dcipher import cli
from dcipher.domain.recording import BUS_OFF, SCREEN, SCREEN_LOG, RecordingHeader, TripEvent
from dcipher.domain.screen_journal import ScreenNote, screen_journal
from dcipher.infrastructure.tripformat import TripWriter


def log(ms: int, text: bytes) -> TripEvent:
    return TripEvent(ms, SCREEN_LOG, text.hex())


EVENTS = [
    TripEvent(5, SCREEN, "01"),
    log(10, b"1 start\r\n2 wi"),
    TripEvent(15, BUS_OFF, ""),
    log(20, b"ndow\r\n\r\n"),
    TripEvent(25, SCREEN, "63"),
    log(30, b"3 \xff cut"),
]


def test_lines_are_put_back_together_and_dated_by_their_first_piece():
    assert list(screen_journal(EVENTS)) == [
        ScreenNote(5, True, "key mounted"),
        ScreenNote(10, False, "1 start"),
        ScreenNote(10, False, "2 window"),
        ScreenNote(20, False, ""),
        ScreenNote(25, True, "use 99 of the key"),
        ScreenNote(30, False, "3 \ufffd cut"),
    ]


def test_the_command_prints_the_journal_of_a_recording(tmp_path, capsys):
    path = tmp_path / "capture.bin"
    with path.open("wb") as out:
        writer = TripWriter(out, RecordingHeader("poll", 1, 1, 0, "auto"))
        for event in EVENTS:
            writer.add(event)
    assert cli.main(["screenlog", str(path)]) == 0
    assert capsys.readouterr().out.splitlines()[:2] == ["     0.005 * key mounted", "     0.010   1 start"]


@pytest.mark.parametrize("content", [b"", b"x" * 64])
def test_the_command_refuses_another_file(tmp_path, capsys, content):
    path = tmp_path / "other.bin"
    path.write_bytes(content)
    assert cli.main(["screenlog", str(path)]) == 2
    assert "other.bin" in capsys.readouterr().err
