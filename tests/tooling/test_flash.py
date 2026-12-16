"""firmware/flash.sh: build, signature, then the bridge asked of the key, then esptool at once, without a board.

The script runs from a copy next to stub `idf.sh`, `sign.sh` and `tools/usb_bridge.py`; ESP-IDF's export.sh and
`python` are stubs that record their calls.
"""

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

FLASH = Path(__file__).resolve().parents[2] / "firmware" / "flash.sh"
BASH = shutil.which("bash")
FLASH_ARGS = "0x0 bootloader/bootloader.bin\n0x10000 slcan_bridge.bin\n"


def _executable(path: Path, body: str) -> None:
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC)


@pytest.fixture
def bench(tmp_path):
    firmware = tmp_path / "firmware"
    (firmware / "tools").mkdir(parents=True)
    shutil.copy(FLASH, firmware / "flash.sh")
    log = tmp_path / "log"
    log.touch()
    _executable(firmware / "idf.sh", f'#!/bin/sh\necho "idf.sh $*" >> "{log}"\n')
    _executable(firmware / "sign.sh", f'#!/bin/sh\necho "sign.sh $*" >> "{log}"\nexit ${{SIGN_CODE:-0}}\n')
    bridge = firmware / "tools" / "usb_bridge.py"
    idf = tmp_path / "idf"
    idf.mkdir()
    (idf / "export.sh").write_text(f'echo "export.sh" >> "{log}"\n')
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    _executable(bin_dir / "python", f'#!/bin/sh\necho "python $* in $(pwd)" >> "{log}"\n')
    build = tmp_path / "build"
    build.mkdir()
    (build / "flash_args").write_text(FLASH_ARGS)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "IDF_PATH": str(idf),
        "DCIPHER_FW_BUILD": str(build),
    }

    def run(*args, bridge_body='print("/dev/ttyACM5")', extra=None):
        bridge.write_text(f'import sys\nprint("usb_bridge", file=open("{log}", "a"))\n{bridge_body}\n')
        result = subprocess.run(
            [BASH, str(firmware / "flash.sh"), *args],
            check=False,
            env={**env, **(extra or {})},
            capture_output=True,
            text=True,
            timeout=20,
        )
        return result, log.read_text().splitlines()

    return run, build


def test_bridge_asked_after_the_build_then_esptool(bench):
    run, build = bench
    result, calls = run()
    assert result.returncode == 0, result.stderr
    signing = f"sign.sh {build}/slcan_bridge.bin {build}/slcan_bridge-signed.bin"
    assert calls[:4] == ["idf.sh build", signing, "export.sh", "usb_bridge"]
    assert calls[4].startswith("python -m esptool --chip esp32s3 -p /dev/ttyACM5 ")
    assert calls[4].endswith(f"write-flash @flash_args_signed in {build}")
    assert (build / "flash_args_signed").read_text() == FLASH_ARGS.replace("bridge.bin", "bridge-signed.bin")


def test_unsigned_image_never_flashed(bench):
    run, _ = bench
    result, calls = run(extra={"SIGN_CODE": "1"})
    assert result.returncode != 0
    assert "usb_bridge" not in calls and not any(call.startswith("python ") for call in calls)


def test_given_port_skips_the_bridge(bench):
    run, _ = bench
    result, calls = run("/dev/ttyACM9")
    assert result.returncode == 0, result.stderr
    assert "usb_bridge" not in calls
    assert "-p /dev/ttyACM9 " in calls[-1]


def test_no_bridge_no_esptool(bench):
    run, _ = bench
    result, calls = run(bridge_body="sys.exit(2)")
    assert result.returncode != 0
    assert not any(call.startswith("python ") for call in calls)


def test_rollback_test_image_flashed_from_its_own_build(bench, tmp_path):
    run, _ = bench
    cache = tmp_path / "cache"
    result, calls = run(extra={"DCIPHER_FW_BUILD": "", "XDG_CACHE_HOME": str(cache), "DCIPHER_ROLLBACK_TEST": "1"})
    assert result.returncode != 0  # the stub build made no directory: nothing to flash
    rbtest = cache / "voiture-ecu" / "firmware-build-wican-rbtest"
    rbtest.mkdir(parents=True)
    (rbtest / "flash_args").write_text(FLASH_ARGS)
    result, calls = run(extra={"DCIPHER_FW_BUILD": "", "XDG_CACHE_HOME": str(cache), "DCIPHER_ROLLBACK_TEST": "1"})
    assert result.returncode == 0, result.stderr
    assert calls[-1].endswith(f"in {cache}/voiture-ecu/firmware-build-wican-rbtest")
