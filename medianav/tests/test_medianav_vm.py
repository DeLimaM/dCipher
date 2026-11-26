"""medianav/vm: the unit's Windows CE kernel boots in the QEMU machine `medianav` until its launcher starts, and
with an eMMC image the launcher runs the program it finds on \\Storage Card.

Needs a QEMU built by medianav/vm/build.sh and the unit's kernel as a flat image; both stay outside the repository,
so the tests are skipped when either is missing. The machine runs with -icount, which makes the boot deterministic.
The eMMC boot also needs the MIPS build of hello.exe (`make` in medianav/) and the tools of make_emmc.py.
"""

import importlib.util
import os
import re
import shutil
import struct
import subprocess
import time
from pathlib import Path

import pytest

CACHE = Path.home() / ".cache" / "voiture-ecu"
QEMU = Path(os.environ.get("MEDIANAV_QEMU", CACHE / "qemu-build" / "qemu-system-mipsel"))
KERNEL = Path(os.environ.get("MEDIANAV_KERNEL", CACHE / "medianav-vm" / "nk528.flat"))
HELLO = Path(os.environ.get("MEDIANAV_HELLO", CACHE / "medianav-build" / "mips" / "hello.exe"))
MAKE_EMMC = Path(__file__).resolve().parents[1] / "vm" / "make_emmc.py"
EMMC_TOOLS = all(shutil.which(tool) for tool in ("sfdisk", "mkfs.fat", "mcopy", "mtype"))
BOOT_TIMEOUT = 90
PROGRAM_TIMEOUT = 60

# Debug lines of the 5.2.8 kernel, in boot order: OAL, the first drivers (DRVMGR is one of the unit's drivers),
# the display driver that GWES loads, then the unit's launcher (started from HKLM\init after GWES).
MILESTONES = [
    "Au13xx AA (PRId 800C8000)",
    "-OEMInit",
    "MEMPOOL: Found      LCD Memory Region(2)",
    "[DRVMGR] Driver Manager is initialized.",
    "Using panel 11 Innonux 800x480 BPP:16",
    "LCD Register re-init",
    "[LAUNCHER] ULC launcher started.",
]

pytestmark = pytest.mark.skipif(
    not (QEMU.is_file() and KERNEL.is_file()), reason="medianav QEMU build or kernel image missing"
)


def qemu_command(work, *extra):
    """The machine with the unit's kernel; UART2 (the kernel's debug output) goes to work/uart2.txt."""
    return [
        str(QEMU),
        "-M",
        "medianav",
        "-kernel",
        str(KERNEL),
        "-icount",
        "shift=1,align=off,sleep=off",
        "-display",
        "none",
        "-monitor",
        "stdio",
        "-nic",
        "none",
        "-serial",
        "null",
        "-serial",
        "null",
        "-serial",
        f"file:{work / 'uart2.txt'}",
        "-d",
        "unimp,guest_errors",
        "-D",
        str(work / "unimp.log"),
        *extra,
    ]


def wait_for(qemu, condition, timeout):
    """Polls condition() every half second while QEMU runs; returns its last value."""
    deadline = time.monotonic() + timeout
    value = condition()
    while not value and time.monotonic() < deadline and qemu.poll() is None:
        time.sleep(0.5)
        value = condition()
    return value


def monitor(qemu, command):
    qemu.stdin.write(f"{command}\n".encode())
    qemu.stdin.flush()


def serial_text(work):
    uart2 = work / "uart2.txt"
    return uart2.read_text(errors="replace") if uart2.exists() else ""


def stop(qemu):
    """Quits QEMU (killing it if the monitor does not answer); returns its error output."""
    try:
        if qemu.poll() is None:
            monitor(qemu, "quit")
            qemu.wait(timeout=20)
    finally:
        qemu.kill()
        stderr = qemu.communicate()[1].decode(errors="replace")
    return stderr


def read_ppm(path):
    """(width, height, pixels) of a binary PPM, as QEMU's screendump writes it; None while incomplete."""
    data = path.read_bytes() if path.exists() else b""
    header = re.match(rb"P6\s+(\d+)\s+(\d+)\s+255\s", data)
    if not header:
        return None
    width, height = int(header[1]), int(header[2])
    pixels = data[header.end() :]
    return (width, height, pixels) if len(pixels) == width * height * 3 else None


@pytest.fixture(scope="module")
def boot(tmp_path_factory):
    """Boots once until the launcher starts, then dumps the LCD; returns serial lines, unimp log and screen dump."""
    work = tmp_path_factory.mktemp("medianav-vm")
    screen = work / "screen.png"
    qemu = subprocess.Popen(
        qemu_command(work), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
    )
    try:
        wait_for(qemu, lambda: MILESTONES[-1] in serial_text(work), BOOT_TIMEOUT)
        if qemu.poll() is None:
            monitor(qemu, f"screendump {screen} -f png")
    finally:
        stderr = stop(qemu)
    lines = serial_text(work).replace("\r", "").splitlines()
    return lines, (work / "unimp.log").read_text(), screen, stderr


def load_make_emmc():
    spec = importlib.util.spec_from_file_location("make_emmc", MAKE_EMMC)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def program_log(image, start):
    """Log that hello.exe, started as \\Storage Card\\System\\UpgradeManager.exe, writes next to itself."""
    env = dict(os.environ, MTOOLS_SKIP_CHECK="1")
    result = subprocess.run(
        ["mtype", "-i", f"{image}@@{start * 512}", "::/System/UpgradeManager.log"],
        capture_output=True,
        check=False,
        env=env,
    )
    return result.stdout.decode(errors="replace")


@pytest.fixture(scope="module")
def emmc_boot(tmp_path_factory):
    """Boots with a small eMMC image whose \\Storage Card\\System\\UpgradeManager.exe is hello.exe, which the launcher
    starts when the volume arrives; waits for hello's log and window. Returns serial lines, unimp log, hello's log,
    the LCD dump and QEMU's error output."""
    if not (HELLO.is_file() and EMMC_TOOLS):
        pytest.skip("hello.exe MIPS build or eMMC image tools missing")
    work = tmp_path_factory.mktemp("medianav-emmc")
    system = work / "unit" / "Storage Card" / "System"
    system.mkdir(parents=True)
    shutil.copyfile(HELLO, system / "UpgradeManager.exe")
    image, screen = work / "emmc.img", work / "screen.ppm"
    start = load_make_emmc().build(work / "unit", image, [33, 33, 33, 33])[0][0]

    def window_shown():
        monitor(qemu, f"screendump {screen}")
        time.sleep(1)
        frame = read_ppm(screen)
        return "paint" in program_log(image, start) and frame and len(set(frame[2])) > 1

    command = qemu_command(work, "-drive", f"if=none,id=emmc,format=raw,file={image}")
    qemu = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        wait_for(qemu, lambda: "Start launcher" in serial_text(work), BOOT_TIMEOUT)
        wait_for(qemu, window_shown, PROGRAM_TIMEOUT)
    finally:
        stderr = stop(qemu)
    lines = serial_text(work).replace("\r", "").splitlines()
    return lines, (work / "unimp.log").read_text(), program_log(image, start), read_ppm(screen), stderr


def test_unit_kernel_boots_until_the_launcher_starts(boot):
    lines, unimp, _, stderr = boot
    positions = [next((i for i, line in enumerate(lines) if m in line), None) for m in MILESTONES]
    assert None not in positions, f"missing milestones {positions}; qemu: {stderr}; serial tail: {lines[-5:]}"
    assert positions == sorted(positions)
    # The catch-all logs the guest PC of each access; recovering that PC must leave the guest undisturbed.
    assert not any("Exception" in line for line in lines), lines[-3:]
    assert "medianav:" in unimp  # the catch-all logs what the drivers touch


def test_lcd_screen_has_the_size_the_display_driver_set(boot):
    _, _, screen, stderr = boot
    data = screen.read_bytes() if screen.exists() else b""
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"no screen dump; qemu: {stderr}"
    assert struct.unpack(">II", data[16:24]) == (800, 480)


def test_launcher_starts_our_program_from_the_emmc(emmc_boot):
    lines, unimp, log, _, stderr = emmc_boot
    assert "SDIOInitializeSlot:: Slot:0x0" in lines
    assert any("setting for 8 bit mode" in line for line in lines), "the SD bus driver switched the card to 8 bits"
    assert "window created" in log, f"hello's log: {log!r}; qemu: {stderr}; serial tail: {lines[-5:]}"
    assert "800x480, paint 1" in log
    assert "eMMC read" not in unimp and "eMMC write" not in unimp  # every access stayed inside the image


def test_our_program_window_reaches_the_lcd(emmc_boot):
    *_, frame, stderr = emmc_boot
    assert frame, f"no screen dump; qemu: {stderr}"
    width, height, pixels = frame
    assert (width, height) == (800, 480)
    assert len(set(pixels)) > 1  # not the black screen of the boot
