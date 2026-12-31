"""bench/record.sh: order of the steps and shutdown, with stubs, without board or bus."""

import os
import shutil
import signal
import stat
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "bench" / "record.sh"
BASH = shutil.which("bash")


def stub(folder: Path, name: str, journal: Path, rest: str = "") -> Path:
    path = folder / name
    path.write_text(f'#!/bin/sh\necho "{name} $*" >> "{journal}"\n{rest}\n')
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return path


def board(tty_sys: Path, name: str, vendor: str) -> None:
    usb = tty_sys / name / "usb"
    (usb / "interface").mkdir(parents=True)
    (usb / "idVendor").write_text(vendor + "\n")
    (tty_sys / name / "device").symlink_to(usb / "interface")


@pytest.fixture
def rig(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    journal = tmp_path / "journal"
    journal.touch()
    tty_sys = tmp_path / "tty"
    tty_sys.mkdir()
    stub(bin_dir, "sudo", journal, '"$@"')
    bridge = stub(bin_dir, "pont", journal)
    logger = stub(bin_dir, "logger", journal)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "RECORD_BRIDGE": str(bridge),
        "RECORD_LOGGER": str(logger),
        "RECORD_TTY_SYS": str(tty_sys),
        "RECORD_ATTEMPTS": "2",
        "RECORD_WAIT": "0",
    }

    def run(entry="\n\n"):
        result = subprocess.run(
            [BASH, str(SCRIPT)], check=False, env=env, input=entry, capture_output=True, text=True, timeout=30
        )
        return result, journal.read_text().splitlines()

    run.env = env
    return run, bin_dir, tty_sys, journal


def test_the_order_of_the_steps_and_the_closing(rig):
    run, _, tty_sys, _ = rig
    board(tty_sys, "ttyACM1", "303a")
    result, journal = run()
    assert result.returncode == 0, result.stdout
    assert "Board found on /dev/ttyACM1" in result.stdout
    assert "ENGINE RUNNING" in result.stdout
    bridge = [line for line in journal if line.startswith("pont ")]
    assert bridge == ["pont down", "pont up --normal /dev/ttyACM1", "pont down"]
    assert "logger record --iface can0 --transmit-on-real-bus --no-uds" in journal
    assert journal.index("pont up --normal /dev/ttyACM1") < journal.index(
        "logger record --iface can0 --transmit-on-real-bus --no-uds"
    )
    assert journal[-2:] == ["pont down", "logger build"]  # the bus first, then the trip made for the dashboard
    assert not any(line.startswith("logger dash") for line in journal)  # no dashboard during the recording
    assert "dcipher dash" in result.stdout


def test_other_serial_ports_are_ignored(rig):
    run, _, tty_sys, _ = rig
    board(tty_sys, "ttyACM0", "1234")
    board(tty_sys, "ttyACM1", "303a")
    assert "/dev/ttyACM1" in run()[0].stdout


def test_nothing_is_sent_without_a_board(rig):
    run, _, _, _ = rig
    result, journal = run()
    assert result.returncode == 1
    assert "Board not found" in result.stdout and "FAILED" in result.stdout
    assert journal == []


def test_nothing_is_recorded_without_a_bridge(rig):
    run, bin_dir, tty_sys, log_path = rig
    board(tty_sys, "ttyACM0", "303a")
    stub(bin_dir, "pont", log_path, 'case "$1" in up) exit 1;; esac')
    result, journal = run()
    assert result.returncode == 1 and "could not bring up can0" in result.stdout
    assert not [line for line in journal if line.startswith("logger record")]


def test_an_error_of_record_closes_the_bridge_all_the_same(rig):
    run, bin_dir, tty_sys, log_path = rig
    board(tty_sys, "ttyACM0", "303a")
    stub(bin_dir, "logger", log_path, 'case "$1" in record) exit 2;; esac')
    result, journal = run()
    assert result.returncode == 2 and "error (2)" in result.stdout
    assert [line for line in journal if line.startswith("pont ")][-1] == "pont down"


def test_ctrl_c_stops_the_recording_and_closes_the_bridge(rig, tmp_path):
    _, bin_dir, tty_sys, log_path = rig
    board(tty_sys, "ttyACM0", "303a")
    stub(
        bin_dir,
        "logger",
        log_path,
        f'case "$1" in record) : > "{tmp_path}/en_cours"; exec sleep 30;; esac',
    )
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "RECORD_BRIDGE": str(bin_dir / "pont"),
        "RECORD_LOGGER": str(bin_dir / "logger"),
        "RECORD_TTY_SYS": str(tty_sys),
    }
    # A shell has what it starts in the background ignore Ctrl-C, tests included.
    process = subprocess.Popen(
        ["env", "--default-signal=INT", BASH, str(SCRIPT)],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    process.stdin.write("\n")
    process.stdin.flush()
    end = time.monotonic() + 15
    while not (tmp_path / "en_cours").exists() and time.monotonic() < end:
        time.sleep(0.05)
    assert (tmp_path / "en_cours").exists()
    os.killpg(process.pid, signal.SIGINT)  # like Ctrl-C: the whole process group receives it
    output, _ = process.communicate("\n", timeout=15)
    assert "Done" in output
    bridge = [line for line in log_path.read_text().splitlines() if line.startswith("pont ")]
    assert bridge[-1] == "pont down" and bridge.count("pont down") == 2


def test_with_arguments_the_script_hands_over_to_dcipher(rig):
    run, _, tty_sys, log_path = rig
    board(tty_sys, "ttyACM0", "303a")
    result = subprocess.run(
        [BASH, str(SCRIPT), "board", "status"], check=False, env=run.env, capture_output=True, text=True
    )
    assert result.returncode == 0
    assert log_path.read_text().splitlines() == ["logger board status"]
