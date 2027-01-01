"""bench/bridge.sh: listen-only by default, WiCAN mode, without touching the system.

System commands are replaced by stubs that record their arguments.
"""

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

BRIDGE = Path(__file__).resolve().parents[2] / "bench" / "bridge.sh"
BASH = shutil.which("bash")
STUBS = ("modprobe", "slcand", "ip", "pkill")


def _stub(folder: Path, name: str, journal: Path, rest: str = "") -> None:
    path = folder / name
    path.write_text(f'#!/bin/sh\necho "{name} $*" >> "{journal}"\n{rest}\n')
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


@pytest.fixture
def rig(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    journal = tmp_path / "journal"
    journal.touch()
    for name in STUBS:
        _stub(bin_dir, name, journal)
    link = tmp_path / "netcan0"
    env = {**os.environ, "PATH": f"{bin_dir}:/usr/bin:/bin", "BRIDGE_LINK": str(link)}

    def run(*args, path=None):
        call_env = {**env, "PATH": path} if path else env
        result = subprocess.run(
            [BASH, str(BRIDGE), *args], check=False, env=call_env, capture_output=True, text=True, timeout=20
        )
        return result, journal.read_text().splitlines()

    return run, bin_dir, journal, link


def _socat_ok(bin_dir, journal, link):
    _stub(bin_dir, "socat", journal, f'touch "{link}"')


def test_usb_listens_only_by_default(rig):
    run, *_ = rig
    result, calls = run("up")
    assert result.returncode == 0
    assert "slcand -l -c -s6 /dev/ttyACM0 can0" in calls
    assert "listen-only" in result.stdout


def test_usb_normal_mode_is_explicit(rig):
    run, *_ = rig
    result, calls = run("up", "--normal", "/dev/ttyACM1")
    assert "slcand -o -c -s6 /dev/ttyACM1 can0" in calls
    assert "NORMAL" in result.stdout


def test_wican_listens_only_at_the_default_address(rig):
    run, bin_dir, journal, link = rig
    _socat_ok(bin_dir, journal, link)
    result, calls = run("up", "--wican")
    assert result.returncode == 0
    assert f"socat tcp:192.168.80.1:35000,connect-timeout=5 pty,link={link},raw,echo=0" in calls
    assert f"slcand -l -c -s6 {link} can0" in calls


def test_wican_address_and_normal_mode(rig):
    run, bin_dir, journal, link = rig
    _socat_ok(bin_dir, journal, link)
    _, calls = run("up", "--wican=10.0.0.5:3333", "--normal")
    assert any(a.startswith("socat tcp:10.0.0.5:3333,") for a in calls)
    assert f"slcand -o -c -s6 {link} can0" in calls


def test_an_unreachable_wican_does_not_start_slcand(rig):
    run, bin_dir, journal, _ = rig
    _stub(bin_dir, "socat", journal, "exit 1")
    result, calls = run("up", "--wican")
    assert result.returncode == 1
    assert "unreachable" in result.stderr
    assert not any(a.startswith("slcand") for a in calls)


def test_wican_without_socat_explains_how_to_install_it(rig):
    run, bin_dir, _, _ = rig
    result, calls = run("up", "--wican", path=str(bin_dir))
    assert result.returncode == 1
    assert "apt install socat" in result.stderr
    assert not any(a.startswith("slcand") for a in calls)


def test_down_stops_slcand_then_socat(rig):
    run, _, _, link = rig
    link.touch()
    result, calls = run("down")
    assert result.returncode == 0
    stops = [a for a in calls if a.startswith("pkill")]
    assert stops == ["pkill -f slcand .* can0", f"pkill -f socat .*{link}"]
    assert not link.exists()


@pytest.mark.parametrize("arg", ["--wican=192.168.80.1", "--inconnu", "ttyACM0"])
def test_a_wrong_argument_is_refused(rig, arg):
    run, *_ = rig
    result, calls = run("up", arg)
    assert result.returncode == 2
    assert not any(a.startswith("slcand") for a in calls)


def test_no_action_shows_the_help(rig):
    run, *_ = rig
    result, _ = run()
    assert result.returncode == 2
    assert "--wican" in result.stdout
