"""medianav/vm/libvirt_domain.py: libvirt session domain for the MediaNav machine."""

import importlib.util
import subprocess
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "vm" / "libvirt_domain.py"
Q = "{http://libvirt.org/schemas/domain/qemu/1.0}"


def _load():
    spec = importlib.util.spec_from_file_location("libvirt_domain", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


libvirt_domain = _load()


def _args(root):
    return [arg.get("value") for arg in root.find(f"{Q}commandline")]


def test_domain_runs_the_medianav_machine_with_the_flat_kernel_and_a_vnc_view(tmp_path):
    root = ET.fromstring(
        libvirt_domain.domain_xml(
            "nav", tmp_path / "e.img", emulator=tmp_path / "qemu", kernel=tmp_path / "nk.flat", work=tmp_path
        )
    )
    assert root.get("type") == "qemu"
    assert root.findtext("name") == "nav"
    assert root.find("memory").get("unit") == "MiB"
    assert root.findtext("memory") == "256"
    os_type = root.find("os/type")
    assert (os_type.get("arch"), os_type.get("machine")) == ("mipsel", "medianav")
    assert root.findtext("os/kernel") == str(tmp_path / "nk.flat")
    assert root.findtext("devices/emulator") == str(tmp_path / "qemu")
    assert root.find("devices/graphics").get("type") == "vnc"
    assert root.find("devices/graphics/listen").get("address") == "127.0.0.1"
    assert root.find("devices/video/model").get("type") == "none"
    assert root.find("devices/memballoon").get("model") == "none"
    usb = root.find("devices/controller")
    assert (usb.get("type"), usb.get("model")) == ("usb", "none")


def test_command_line_keeps_the_image_read_only_and_the_uarts_in_order(tmp_path):
    root = ET.fromstring(libvirt_domain.domain_xml("nav", tmp_path / "e.img", work=tmp_path))
    args = _args(root)
    assert args[args.index("-icount") + 1] == libvirt_domain.ICOUNT
    assert args[args.index("-machine") + 1] == f"micom=on,micom-table={tmp_path / 'micom-table.txt'},mali=on"
    drive = args[args.index("-drive") + 1]
    assert f"file={tmp_path / 'e.img'}" in drive
    assert "id=emmc" in drive
    assert drive.endswith("snapshot=on")
    serials = [args[i + 1] for i, arg in enumerate(args) if arg == "-serial"]
    assert serials == ["null", f"file:{tmp_path / 'virt-uart1.bin'}", f"file:{tmp_path / 'virt-uart2.txt'}"]


def test_print_writes_the_xml_without_calling_virsh(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(libvirt_domain, "WORK", tmp_path / "work")
    calls = []
    assert libvirt_domain.main(["--print", "--image", str(tmp_path / "e.img")], run=calls.append) == 0
    assert calls == []
    root = ET.fromstring(capsys.readouterr().out)
    args = _args(root)
    assert f"file={tmp_path / 'e.img'}" in args[args.index("-drive") + 1]
    assert not (tmp_path / "work").exists()  # the table is written only when the domain is defined


def test_define_refuses_when_a_file_is_missing(tmp_path, capsys):
    calls = []
    assert libvirt_domain.main(["--image", str(tmp_path / "absent.img")], run=calls.append) == 1
    assert calls == []
    assert "absent.img" in capsys.readouterr().err


@pytest.mark.parametrize(("returncode", "uuid"), [(0, "a4d0-uuid"), (1, None)])
def test_define_passes_the_xml_to_virsh_in_the_session(tmp_path, monkeypatch, returncode, uuid):
    for name in ("EMULATOR", "KERNEL"):
        path = tmp_path / name
        path.touch()
        monkeypatch.setattr(libvirt_domain, name, path)
    work = tmp_path / "work"
    monkeypatch.setattr(libvirt_domain, "WORK", work)
    image = tmp_path / "e.img"
    image.touch()
    calls = []

    def run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return subprocess.CompletedProcess(cmd, returncode, stdout="a4d0-uuid\n" if returncode == 0 else "")

    assert libvirt_domain.main(["--image", str(image), "--name", "nav"], run=run) == 0
    [(query, _), (cmd, kwargs)] = calls
    assert query == ["virsh", "-c", "qemu:///session", "domuuid", "nav"]
    assert cmd == ["virsh", "-c", "qemu:///session", "define", "/dev/stdin"]
    assert kwargs["check"] is True
    root = ET.fromstring(kwargs["input"])
    assert root.findtext("name") == "nav"
    assert root.findtext("uuid") == uuid
    args = _args(root)
    assert args[args.index("-machine") + 1] == f"micom=on,micom-table={work / 'micom-table.txt'},mali=on"
    table = (work / "micom-table.txt").read_text().splitlines()
    assert [line for line in table if not line.startswith("#")] == ["boot 0004"]
