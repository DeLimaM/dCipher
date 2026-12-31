"""Real integration: kernel (vcan + can-isotp), simulator and logger.

Skipped if vcan0 does not exist (creation: see docs/recording.md).
"""

import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from dcipher.infrastructure.tripfile import TripFile

VCAN = "vcan0"


def _vcan_up() -> bool:
    try:
        s = socket.socket(socket.AF_CAN, socket.SOCK_DGRAM, socket.CAN_ISOTP)
        s.bind((VCAN, 0x7E8, 0x7E0))
        s.close()
        return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(not _vcan_up(), reason="no vcan0, or no can-isotp module")


def test_sim_and_record_on_vcan(tmp_path):
    exe = Path(sys.executable).with_name("dcipher")
    sim = subprocess.Popen([exe, "sim", "--iface", VCAN, "--duration", "6"])
    try:
        time.sleep(0.5)
        res = subprocess.run(
            [exe, "record", "--iface", VCAN, "--out", tmp_path, "--duration", "3"],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
    finally:
        sim.terminate()
        sim.wait(5)
    assert "missed 0/" in res.stdout
    subprocess.run([exe, "build", "--out", tmp_path], check=True, capture_output=True)
    trip = TripFile(next(tmp_path.glob("*.trip"))).content()
    assert ("vin", "SIMULATEUR0000001") in {(event.kind, event.detail) for event in trip.events}
    assert len(trip.samples["boost_kpa"][0]) > 0
