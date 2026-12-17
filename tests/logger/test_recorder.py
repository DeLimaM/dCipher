import sqlite3

import can
from conftest import segment

from dcipher.infrastructure.sessions.raw_frame import RawFrame
from dcipher.infrastructure.sessions.raw_log import RawLog
from dcipher.infrastructure.sessions.session_db import SessionDb
from dcipher.logger.recorder import Recorder


def test_recorder_end_to_end(tmp_path, defs):
    raw = RawLog(tmp_path / "s.log")
    db = SessionDb(tmp_path / "s.sqlite", defs, iface="vcan0", mode="poll", raw_file="s.log", tool_version="t")
    rec = Recorder(defs, raw, db, "vcan0")
    msgs = [can.Message(timestamp=1.0, arbitration_id=0x7E0, is_extended_id=False, data=segment(b"\x01\x0c")[0])]
    msgs += [
        can.Message(timestamp=1.01, arbitration_id=0x7E8, is_extended_id=False, data=f)
        for f in segment(b"\x41\x10\x03\x20")
    ]
    vin = bytes([0x49, 0x02, 0x01]) + b"VF1SDRA0123456789"
    msgs += [can.Message(timestamp=1.1, arbitration_id=0x7E8, is_extended_id=False, data=f) for f in segment(vin)]
    msgs.append(can.Message(timestamp=1.2, arbitration_id=0x18DAF110, is_extended_id=True, data=b"\x01"))
    msgs.append(can.Message(timestamp=1.3, arbitration_id=0x7E8, is_extended_id=False, is_remote_frame=True))
    msgs.append(can.Message(timestamp=1.4, arbitration_id=0x20000080, is_error_frame=True))
    for m in msgs:
        rec.on_message_received(m)
    rec.add_events([])
    raw.close()
    db.close()
    assert rec.frames == len(msgs) - 1 and rec.error_frames == 1
    assert raw.count == rec.frames
    con = sqlite3.connect(tmp_path / "s.sqlite")
    assert con.execute("SELECT ts, signal, value FROM sample").fetchall() == [(1.01, "maf", 8.0)]
    assert con.execute("SELECT vin FROM session").fetchone() == ("VF1SDRA0123456789",)
    kinds = [k for (k,) in con.execute("SELECT kind FROM event")]
    assert kinds == ["vin", "error_frame"]


def test_mode_eco_enregistre_et_dans_la_table_signal(tmp_path, defs):
    db = SessionDb(tmp_path / "s.sqlite", defs, iface="vcan0", mode="poll", raw_file=None, tool_version="t")
    rec = Recorder(defs, None, db, "vcan0")
    for ts, fin in ((1.0, "41"), (1.1, "41"), (2.0, "42"), (3.0, "41")):
        rec.handle(
            RawFrame(ts=ts, iface="vcan0", can_id=0x5DE, ext=False, rtr=False, data=bytes.fromhex("00" * 7 + fin))
        )
    db.close()
    con = sqlite3.connect(tmp_path / "s.sqlite")
    assert con.execute("SELECT ts, value FROM sample WHERE signal='eco_mode' ORDER BY ts").fetchall() == [
        (1.0, 1.0),
        (2.0, 2.0),
        (3.0, 1.0),
    ]
    assert con.execute("SELECT source FROM signal WHERE name='eco_mode'").fetchone()[0].startswith("can:5DE:")
    con.close()
