"""Board over USB: dialogue with the (simulated) board, status of the board and its archive, microSD."""

import types
from pathlib import Path

import pytest

from dcipher import cli
from dcipher.board import commands as board_commands
from dcipher.board import usb as board_module
from dcipher.board.usb import Board, BoardError, BoardInfo, open_port

DEFINITIONS = Path(__file__).resolve().parents[2] / "definitions.yaml"


class SimulatedBoard:
    """Same dialogue as usb_service.c, behind the pyserial interface."""

    def __init__(self):
        self.buffer = bytearray()
        self.opened = True
        self.silence = False
        self.channel_open = False
        self.timeout = 3.0
        self.xi = "XI auto-20-wican 2026-11-11.1 sd 200 7791000 2 1"
        self.xd = "XD ready 1 30436 1a2b3c4d 7791000 1201 1001 0 12 0"
        self.xt = "XT ok 86 0 30436"
        self.delays = []

    def write(self, data):
        if data != b"\r" and not self.silence:
            self.buffer += self._answer(data[:-1].decode())

    def flush(self):
        pass

    def reset_input_buffer(self):
        self.buffer.clear()

    def close(self):
        self.opened = False

    def read_until(self, end, size):
        i = self.buffer.find(end)
        if i < 0:
            output = bytes(self.buffer)
            self.buffer.clear()
            return output
        output = bytes(self.buffer[: i + 1])
        del self.buffer[: i + 1]
        return output

    def _answer(self, line):
        if self.channel_open:
            return b"\a"
        if line == "XI":
            return f"{self.xi}\r".encode()
        if line == "XD":
            return f"{self.xd}\r".encode()
        if line == "XT erase":
            self.delays.append(self.timeout)
            return f"{self.xt}\r".encode()
        return b"XE unknown\r"


@pytest.fixture
def board(monkeypatch):
    simulated = SimulatedBoard()
    monkeypatch.setattr(board_commands, "open_port", lambda port: simulated)
    return simulated


def launched(*action):
    return cli.main(["board", *action])


# ---------------------------------------------------------- dialogue ----


def test_a_status():
    assert Board(SimulatedBoard()).info() == BoardInfo("auto-20-wican", "2026-11-11.1", "sd", 200, 7791000, 2, 1)


def test_stray_bytes_before_the_answer():
    simulated = SimulatedBoard()
    link = Board(simulated)
    simulated.buffer += b"ESP-ROM"
    assert link.info().firmware == "auto-20-wican"


def test_a_silent_board_or_an_open_channel():
    simulated = SimulatedBoard()
    simulated.silence = True
    with pytest.raises(BoardError, match="no answer"):
        Board(simulated).info()
    simulated = SimulatedBoard()
    simulated.channel_open = True
    with pytest.raises(BoardError, match="CAN channel is open"):
        Board(simulated).info()


def test_errors_of_the_board():
    simulated = SimulatedBoard()
    simulated.xi = "XE no-archive"
    with pytest.raises(BoardError, match="no-archive"):
        Board(simulated).info()


@pytest.mark.parametrize("answer", ["XI trop court", "XI a b sd 1 2 3", "XI a b sd 1 2 3 x", "XI a b sd 1 2 3 4 5"])
def test_unexpected_answers(answer):
    simulated = SimulatedBoard()
    link = Board(simulated)
    simulated.xi = answer
    with pytest.raises(BoardError, match="unexpected status"):
        link.info()
    simulated._answer = lambda _: b"\r"
    with pytest.raises(BoardError, match="empty answer"):
        link.info()


def fake_serial(monkeypatch, ports, opens=None):
    errors = type("SerialException", (Exception,), {})
    module = types.ModuleType("serial")
    module.SerialException = errors
    module.Serial = opens or (lambda port, **options: ("ouvert", port, options))
    tools = types.ModuleType("serial.tools")
    polling = types.ModuleType("serial.tools.list_ports")
    polling.comports = lambda: ports
    tools.list_ports = polling
    module.tools = tools
    monkeypatch.setitem(__import__("sys").modules, "serial", module)
    monkeypatch.setitem(__import__("sys").modules, "serial.tools", tools)
    monkeypatch.setitem(__import__("sys").modules, "serial.tools.list_ports", polling)
    return errors


def port(path, vid):
    return types.SimpleNamespace(device=path, vid=vid)


def test_the_port_is_found(monkeypatch):
    fake_serial(monkeypatch, [port("/dev/ttyUSB0", 0x1234), port("/dev/ttyACM3", board_module.ESPRESSIF_VID)])
    assert open_port(None)[1] == "/dev/ttyACM3"
    assert open_port("/dev/given")[1] == "/dev/given"


def test_no_port_or_several(monkeypatch):
    fake_serial(monkeypatch, [])
    with pytest.raises(BoardError, match="not found"):
        open_port(None)
    fake_serial(monkeypatch, [port("a", board_module.ESPRESSIF_VID), port("b", board_module.ESPRESSIF_VID)])
    with pytest.raises(BoardError, match="several"):
        open_port(None)


def test_the_port_is_busy(monkeypatch):
    def refused(port, **_):
        raise OSError("busy")

    fake_serial(monkeypatch, [], opens=refused)
    with pytest.raises(BoardError, match="busy"):
        open_port("/dev/x")


def test_pyserial_is_missing(monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "serial", None)
    with pytest.raises(BoardError, match="pyserial"):
        open_port(None)


# ----------------------------------------------------------- commands ----


def test_the_status_command(board, capsys):
    assert launched("status") == 0
    output = capsys.readouterr().out
    assert "firmware auto-20-wican, poll list 2026-11-11.1" in output
    assert "archive on SD card: 7791000 sectors (29.7 GB)" in output
    assert "waiting for the NAS: 200 sectors (0.8 MB)" in output and "write errors: 1" in output
    board.xi = "XI auto-20 2026-11-11.1 flash 0 3566 0 0"
    assert launched("status") == 0
    assert "archive on internal flash: 3566 sectors" in capsys.readouterr().out
    board.xi = "XI auto-20 2026-11-11.1 none 0 0 0 0"
    assert launched("status") == 1
    assert "nothing is recorded" in capsys.readouterr().out
    assert not board.opened


def test_the_state_of_the_microsd(board, capsys):
    assert launched("sd") == 0
    output = capsys.readouterr().out
    assert "SD card: ready, 29.7 GB, archive 1a2b3c4d" in output and "(new)" not in output
    assert "1200 written" in output and "waiting for the NAS: 200 sectors (0.8 MB)" in output
    assert "found after the last checkpoint: 12" in output
    board.xd = "XD ready 0 30436 1a2b3c4d 7791000 1 1 0 0 1"
    launched("sd")
    assert "(new)" in capsys.readouterr().out
    board.xd = "XD absent 1"
    assert launched("sd") == 1
    assert "SD card: absent (detect pin 1)" in capsys.readouterr().out
    board.xd = "XD none"
    assert launched("sd") == 1
    assert capsys.readouterr().out.strip() == "SD card: none"


@pytest.mark.parametrize("answer", ["XD ready 1 x", "XD ready 1 2 3", "XD"])
def test_an_unreadable_state_of_the_microsd(answer):
    board = SimulatedBoard()
    board.xd = answer
    with pytest.raises(BoardError, match="unexpected SD status"):
        Board(board).sd()


def test_the_check_of_the_microsd(board, capsys):
    assert launched("sd-check") == 2  # without --erase: nothing is sent to the board
    assert "--erase" in capsys.readouterr().err and not board.delays
    erase = ["board", "sd-check", "--erase"]
    assert cli.main(erase) == 0
    assert "SD card OK: 86 blocks written and read back across 29.7 GB" in capsys.readouterr().out
    assert board.delays == [board_module.SD_CHECK_TIMEOUT] and board.timeout == 3.0  # long timeout during the check
    board.xt = "XT bad 86 12 30436"
    assert cli.main(erase) == 1
    assert "12 of 86 blocks read back wrong across 29.7 GB" in capsys.readouterr().err
    board.xt = "XT bad 86 -1 30436"
    assert cli.main(erase) == 1
    assert "a write was refused" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("answer", "message"),
    [("XT absent", "SD card absent"), ("XT", "not answering"), ("XT ok x", "unexpected SD check")],
)
def test_the_check_of_the_microsd_refused(answer, message):
    board = SimulatedBoard()
    board.xt = answer
    with pytest.raises(BoardError, match=message):
        Board(board).sd_check()


def test_no_board(monkeypatch, capsys):
    def missing(port):
        raise BoardError("board not found")

    monkeypatch.setattr(board_commands, "open_port", missing)
    assert launched("status") == 2
    assert "not found" in capsys.readouterr().err
