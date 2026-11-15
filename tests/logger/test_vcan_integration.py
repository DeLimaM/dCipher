"""Real integration: kernel (vcan + can-isotp), simulator and logger.

Skipped if vcan0 does not exist (creation: see firmware/../logger/README).
"""

import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

VCAN = "vcan0"


def _vcan_up() -> bool:
    try:
        s = socket.socket(socket.AF_CAN, socket.SOCK_DGRAM, socket.CAN_ISOTP)
        s.bind((VCAN, 0x7E8, 0x7E0))
        s.close()
        return True
    except OSError:
        return False


pytestmark = pytest.mark.skipif(not _vcan_up(), reason="vcan0 absent ou module can-isotp indisponible")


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
    db = next(tmp_path.glob("*.sqlite"))
    con = sqlite3.connect(db)
    assert con.execute("SELECT vin FROM session").fetchone() == ("SIMULATEUR0000001",)
    assert con.execute("SELECT COUNT(*) FROM sample WHERE signal='boost_kpa'").fetchone()[0] > 0
    raw = next(tmp_path.glob("*.log"))
    # the raw capture gives back the same decoded layer
    subprocess.run([exe, "redecode", raw], check=True, capture_output=True)
    con2 = sqlite3.connect(raw.with_suffix(".redecode.sqlite"))
    q = "SELECT signal, COUNT(*) FROM sample GROUP BY signal ORDER BY signal"
    assert con.execute(q).fetchall() == con2.execute(q).fetchall()
