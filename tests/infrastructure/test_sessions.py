import sqlite3

import pytest

from dcipher.domain.signals.event import Event
from dcipher.domain.signals.sample import Sample
from dcipher.infrastructure.definitions.definitions_parser import DefinitionsParser
from dcipher.infrastructure.sessions.raw_frame import RawFrame
from dcipher.infrastructure.sessions.raw_log import RawLog
from dcipher.infrastructure.sessions.session_db import SessionDb


def test_raw_roundtrip(tmp_path):
    frames = [
        RawFrame(1730000000.123456, "vcan0", 0x7E0, False, False, bytes.fromhex("02010C5555555555")),
        RawFrame(1730000000.2, "vcan0", 0x18DAF110, True, False, b"\x01\x02"),
        RawFrame(1730000000.3, "vcan0", 0x123, False, True, b""),
        RawFrame(1730000000.4, "vcan0", 0x100, False, False, b""),
    ]
    assert frames[0].to_line() == "(1730000000.123456) vcan0 7E0#02010C5555555555\n"
    assert frames[2].to_line() == "(1730000000.300000) vcan0 123#R\n"
    log = RawLog(tmp_path / "s.log")
    for f in frames:
        log.write(f)
    log.flush()
    log.close()
    assert log.count == 4
    (tmp_path / "s.log").open("a").write("\nligne invalide\n(1.0) vcan0 7E0#ABC\n(1.0) vcan0 7E0#" + "00" * 9 + "\n")
    assert list(RawLog.read(tmp_path / "s.log")) == frames


def test_parse_raw_candump_variants():
    assert RawFrame.of_line("(1.000000) can0 7E8#R2\n").rtr
    assert RawFrame.of_line("(1.000000) can0 7e8#0641\n").data == b"\x06\x41"
    assert RawFrame.of_line("pas une trame") is None


def test_session_db(tmp_path, defs):
    path = tmp_path / "s.sqlite"
    db = SessionDb(path, defs, iface="vcan0", mode="poll", raw_file="s.log", tool_version="0.1.0", started_utc="X")
    db.add([Sample(1.0, "maf", 8.0)], [Event(1.0, "vin", "VF1TEST")])
    db.add([], [])
    db.commit()
    db.close(ended_utc="Y")
    assert (db.samples, db.events) == (1, 1)
    con = sqlite3.connect(path)
    assert con.execute("SELECT started_utc, ended_utc, vin, defs_version, mode FROM session").fetchone() == (
        "X",
        "Y",
        "VF1TEST",
        defs.version,
        "poll",
    )
    assert con.execute("SELECT * FROM sample").fetchall() == [(1.0, "maf", 8.0)]
    units = dict(con.execute("SELECT name, source FROM signal").fetchall())
    assert units["maf"] == "01:10" and units["boost_kpa"].startswith("derived:")
    with pytest.raises(FileExistsError):
        SessionDb(path, defs, iface="vcan0", mode="poll", raw_file=None, tool_version="0")


def test_session_db_uds_source(tmp_path):
    d = DefinitionsParser().parse(
        "version: 1\necu: {tx_id: 0x7E0, rx_id: 0x7E8}\nsignals: [{name: x, uds_did: 0x2001, bytes: 1, formula: A}]"
    )
    db = SessionDb(tmp_path / "u.sqlite", d, iface="vcan0", mode="poll", raw_file=None, tool_version="0")
    db.close()
    con = sqlite3.connect(tmp_path / "u.sqlite")
    assert con.execute("SELECT source FROM signal").fetchone() == ("22:2001",)
    assert con.execute("SELECT ended_utc FROM session").fetchone()[0] is not None


def test_utc_iso():
    assert SessionDb.utc_iso(0) == "1970-01-01T00:00:00.000+00:00"
    assert SessionDb.utc_iso().endswith("+00:00")
