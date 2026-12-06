"""firmware/tools/usb_bridge.py: finding the key and the bridge, the request, the wait, without a board."""

import ctypes
import errno
import importlib.util
from pathlib import Path

import pytest

PATH = Path(__file__).resolve().parents[2] / "firmware" / "tools" / "usb_bridge.py"
spec = importlib.util.spec_from_file_location("usb_bridge", PATH)
usb_bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(usb_bridge)


def _usb_device(root: Path, name: str, vid: str, pid: str, bus: str = "1", number: str = "7") -> Path:
    device = root / name
    device.mkdir(parents=True)
    (device / "idVendor").write_text(vid + "\n")
    (device / "idProduct").write_text(pid + "\n")
    (device / "busnum").write_text(bus + "\n")
    (device / "devnum").write_text(number + "\n")
    return device


def _tty(sys_tty: Path, name: str, device: Path) -> None:
    interface = device / f"{device.name}:1.0"
    interface.mkdir()
    (sys_tty / name).mkdir(parents=True)
    (sys_tty / name / "device").symlink_to(interface)


def test_request_matches_the_firmware():
    header = (PATH.parents[1] / "components" / "tripcore" / "include" / "tripusb.h").read_text()
    assert f"#define TU_REQUEST_TYPE 0x{usb_bridge.REQUEST_TYPE:02X}u" in header
    assert f"#define TU_REQUEST_BRIDGE 0x{usb_bridge.REQUEST_BRIDGE:02X}u" in header
    assert f"#define TU_BRIDGE_VALUE 0x{usb_bridge.BRIDGE_VALUE:04X}u" in header
    descriptors = (PATH.parents[2] / "medianav" / "key" / "usb_descriptors.c").read_text()
    assert f"#define VID 0x{usb_bridge.VID:04X}" in descriptors
    assert f"#define PID 0x{usb_bridge.KEY_PID:04X}" in descriptors


def test_ioctl_number_is_the_kernels():
    # _IOWR('U', 0, struct usbdevfs_ctrltransfer), 24 bytes on a 64-bit kernel.
    assert ctypes.sizeof(usb_bridge.usbdevfs_ctrltransfer) == 24
    assert usb_bridge.USBDEVFS_CONTROL == 0xC0185500


def test_find_key_keeps_only_the_keys_identity(tmp_path):
    sys_usb = tmp_path / "sys"
    _usb_device(sys_usb, "1-2", "303a", "4002", "3", "12")
    _usb_device(sys_usb, "1-3", "303a", "1001")
    _usb_device(sys_usb, "1-4", "1a86", "4002")
    (sys_usb / "usb1").mkdir(parents=True)  # a root hub without the attributes
    broken = _usb_device(sys_usb, "1-5", "303a", "4002")
    (broken / "devnum").write_text("x\n")
    assert usb_bridge.find_key(sys_usb, Path("/dev/bus/usb")) == [Path("/dev/bus/usb/003/012")]


def test_find_bridge_reads_the_usb_device_behind_the_tty(tmp_path):
    sys_usb, sys_tty = tmp_path / "usb", tmp_path / "tty"
    _tty(sys_tty, "ttyACM0", _usb_device(sys_usb, "1-1", "1a86", "55d2"))  # the CH342F
    _tty(sys_tty, "ttyACM1", _usb_device(sys_usb, "1-2", "303a", "1001"))
    assert usb_bridge.find_bridge(sys_tty, Path("/dev")) == "/dev/ttyACM1"


def test_find_bridge_without_the_bridge(tmp_path):
    sys_usb, sys_tty = tmp_path / "usb", tmp_path / "tty"
    _tty(sys_tty, "ttyACM0", _usb_device(sys_usb, "1-2", "303a", "4002"))
    assert usb_bridge.find_bridge(sys_tty, Path("/dev")) is None


def test_send_request_sends_the_bridge_request(tmp_path):
    node = tmp_path / "007"
    node.touch()
    seen = []

    def ioctl(fd, request, transfer):
        seen.append(
            (
                request,
                transfer.bRequestType,
                transfer.bRequest,
                transfer.wValue,
                transfer.wIndex,
                transfer.wLength,
                transfer.data,
            )
        )

    usb_bridge.send_request(node, ioctl)
    assert seen == [(usb_bridge.USBDEVFS_CONTROL, 0x40, 0x42, 0xDC1F, 0, 0, None)]


def _failing(code):
    def ioctl(fd, request, transfer):
        raise OSError(code, "error " + str(code))

    return ioctl


def test_send_request_stalled_names_the_waveshare(tmp_path):
    node = tmp_path / "007"
    node.touch()
    with pytest.raises(usb_bridge.BridgeError, match="Waveshare"):
        usb_bridge.send_request(node, _failing(errno.EPIPE))


@pytest.mark.parametrize("code", sorted(usb_bridge.GONE))
def test_send_request_disconnection_is_not_a_failure(tmp_path, code):
    node = tmp_path / "007"
    node.touch()
    usb_bridge.send_request(node, _failing(code))


def test_send_request_other_error(tmp_path):
    node = tmp_path / "007"
    node.touch()
    with pytest.raises(usb_bridge.BridgeError, match="bridge request"):
        usb_bridge.send_request(node, _failing(errno.EINVAL))


def test_send_request_without_access_points_to_udev(tmp_path):
    node = tmp_path / "007"
    node.touch()
    node.chmod(0o400)
    with pytest.raises(usb_bridge.BridgeError, match="udev"):
        usb_bridge.send_request(node, _failing(errno.EINVAL))


def test_send_request_missing_node(tmp_path):
    with pytest.raises(usb_bridge.BridgeError, match="No such file"):
        usb_bridge.send_request(tmp_path / "gone", _failing(errno.EINVAL))


class Board:
    """The key, then the bridge some polls after the request."""

    def __init__(self, keys, bridge_after=None):
        self.keys = keys
        self.bridge_after = bridge_after
        self.sent = []
        self.now = 0.0

    def find_key(self):
        return self.keys

    def find_bridge(self):
        if self.bridge_after is not None and self.sent and self.now >= self.bridge_after:
            return "/dev/ttyACM3"
        return None

    def sleep(self, seconds):
        self.now += seconds

    def get(self, timeout=5.0):
        return usb_bridge.get_bridge(
            timeout,
            finders=(self.find_key, self.find_bridge),
            send=self.sent.append,
            clock=lambda: self.now,
            sleep=self.sleep,
        )


def test_bridge_already_there_sends_nothing():
    board = Board([Path("/dev/bus/usb/001/007")])
    board.find_bridge = lambda: "/dev/ttyACM0"
    assert board.get() == "/dev/ttyACM0"
    assert board.sent == []


def test_request_then_bridge():
    board = Board([Path("/dev/bus/usb/001/007")], bridge_after=1.0)
    assert board.get() == "/dev/ttyACM3"
    assert board.sent == [Path("/dev/bus/usb/001/007")]


def test_no_board():
    with pytest.raises(LookupError):
        Board([]).get()


def test_two_keys_refused():
    board = Board([Path("/dev/bus/usb/001/007"), Path("/dev/bus/usb/001/008")])
    with pytest.raises(usb_bridge.BridgeError, match="leave only the WiCAN"):
        board.get()
    assert board.sent == []


def test_bridge_never_comes():
    board = Board([Path("/dev/bus/usb/001/007")])
    with pytest.raises(usb_bridge.BridgeError, match="did not appear within 5 s"):
        board.get()


def test_main_prints_the_port(monkeypatch, capsys):
    monkeypatch.setattr(usb_bridge, "get_bridge", lambda timeout: f"/dev/ttyACM9 {timeout:g}")
    assert usb_bridge.main(["--timeout", "3"]) == 0
    assert capsys.readouterr().out == "/dev/ttyACM9 3\n"


@pytest.mark.parametrize(
    ("error", "code"),
    [(LookupError("no WiCAN"), 2), (usb_bridge.BridgeError("refused"), 1)],
)
def test_main_failures(monkeypatch, capsys, error, code):
    def fail(timeout):
        raise error

    monkeypatch.setattr(usb_bridge, "get_bridge", fail)
    assert usb_bridge.main([]) == code
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("usb_bridge: ")
