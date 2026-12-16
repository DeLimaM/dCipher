import socket
import sqlite3
import threading

import can
import pytest
from conftest import segment

from dcipher import cli
from dcipher.core import cli_support
from dcipher.infrastructure.definitions.definitions_parser import DefinitionsParser
from dcipher.infrastructure.sessions.frame_recorder import FrameRecorder
from dcipher.infrastructure.sessions.raw_frame import RawFrame
from dcipher.infrastructure.sessions.raw_log import RawLog
from dcipher.logger import commands as logger_commands
from dcipher.logger.poller import PollStats, SignalStats
from dcipher.logger.sim import SimulatedEcu


def test_check_emission_allowed():
    logger_commands.check_emission_allowed("vcan0", "vcan", False, False)
    logger_commands.check_emission_allowed("can0", "can", True, False)  # listen-only
    logger_commands.check_emission_allowed("can0", "can", False, True)  # started explicitly
    with pytest.raises(cli.CliError, match="--transmit-on-real-bus"):
        logger_commands.check_emission_allowed("can0", "can", False, False)


def test_record_refuses_real_bus(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(logger_commands, "iface_kind", lambda iface: "can")
    assert cli.main(["record", "--iface", "can0", "--out", str(tmp_path)]) == 2
    assert "--transmit-on-real-bus" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


def _raw_session(path, ts0=1730000000.0):
    ecu = SimulatedEcu()
    log = RawLog(path)
    t = ts0
    for req in [b"\x09\x02", b"\x01\x0c", b"\x01\x0d", b"\x01\x0b", b"\x01\x33", b"\x01\x5e"]:
        for f in segment(req):
            log.write(RawFrame(t, "vcan0", 0x7E0, False, False, f))
        for f in segment(ecu.respond(req, 3.0)):
            t += 0.001
            log.write(RawFrame(t, "vcan0", 0x7E8, False, False, f))
    log.close()


def test_redecode(tmp_path, capsys):
    raw = tmp_path / "s.log"
    _raw_session(raw)
    assert cli.main(["redecode", str(raw)]) == 0
    out = tmp_path / "s.redecode.sqlite"
    assert "decoded" in capsys.readouterr().out
    con = sqlite3.connect(out)
    signals = {s for (s,) in con.execute("SELECT DISTINCT signal FROM sample")}
    assert {"map_kpa", "baro_kpa", "boost_kpa", "fuel_rate"} <= signals
    assert not signals & {"rpm", "speed"}  # answered by the simulator, but no longer defined: the bus carries them
    assert con.execute("SELECT vin, mode, started_utc FROM session").fetchone() == (
        "SIMULATEUR0000001",
        "redecode",
        "2024-10-27T03:33:20.000+00:00",
    )
    # a second time: the file already exists → clean error
    assert cli.main(["redecode", str(raw)]) == 2


def test_redecode_empty(tmp_path, capsys):
    (tmp_path / "vide.log").write_text("rien\n")
    assert cli.main(["redecode", str(tmp_path / "vide.log")]) == 2
    assert "no readable frame" in capsys.readouterr().err


class FakeEcuLink:
    """Simulated ISO-TP socket: answers like the simulator and publishes the matching
    frames on a python-can virtual bus, as the kernel would."""

    def __init__(self, channel):
        self.tester, self.ecu_side = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.bus = can.Bus(interface="virtual", channel=channel)
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _publish(self, can_id, payload):
        for f in segment(payload):
            self.bus.send(can.Message(arbitration_id=can_id, is_extended_id=False, data=f))

    def _run(self):
        ecu = SimulatedEcu()
        self.ecu_side.settimeout(0.05)
        while not self.stop.is_set():
            try:
                req = self.ecu_side.recv(4095)
            except TimeoutError:
                continue
            if not req:
                return
            self._publish(0x7E0, req)
            resp = ecu.respond(req, 2.0)
            self._publish(0x7E8, resp)
            self.ecu_side.send(resp)

    def close(self):
        self.stop.set()
        self.thread.join()
        self.bus.shutdown()
        self.ecu_side.close()


def test_record_with_simulated_ecu(monkeypatch, tmp_path, capsys):
    channel = f"test-{id(tmp_path)}"
    link = FakeEcuLink(channel)
    real_bus = can.Bus
    monkeypatch.setattr(logger_commands, "iface_kind", lambda iface: "vcan")
    monkeypatch.setattr(logger_commands, "open_isotp_socket", lambda *a: link.tester)
    monkeypatch.setattr(logger_commands.can, "Bus", lambda **kw: real_bus(interface="virtual", channel=channel))
    monkeypatch.setattr(cli_support.signal, "signal", lambda *a: None)
    try:
        assert cli.main(["record", "--out", str(tmp_path), "--duration", "1.5"]) == 0
    finally:
        link.close()
    out = capsys.readouterr().out
    assert "boost_mbar" in out and "rpm " not in out and "missed 0/" in out
    db = next(tmp_path.glob("*.sqlite"))
    con = sqlite3.connect(db)
    assert con.execute("SELECT vin, mode FROM session").fetchone() == ("SIMULATEUR0000001", "poll")
    assert con.execute("SELECT COUNT(*) FROM sample WHERE signal = 'boost_mbar'").fetchone()[0] >= 2
    raw = next(tmp_path.glob("*.log"))
    assert raw.read_text().count("vcan0 7E0#") >= 10


def test_record_listen_only(monkeypatch, tmp_path, capsys):
    channel = f"listen-{id(tmp_path)}"
    real_bus = can.Bus
    monkeypatch.setattr(logger_commands, "iface_kind", lambda iface: "can")
    monkeypatch.setattr(logger_commands.can, "Bus", lambda **kw: real_bus(interface="virtual", channel=channel))
    monkeypatch.setattr(cli_support.signal, "signal", lambda *a: None)
    monkeypatch.setattr(logger_commands, "open_isotp_socket", lambda *a: pytest.fail("aucune émission en écoute seule"))
    sender = real_bus(interface="virtual", channel=channel)
    timer = threading.Timer(
        0.3, lambda: sender.send(can.Message(arbitration_id=0x123, is_extended_id=False, data=b"\x01"))
    )
    timer.start()
    assert cli.main(["record", "--iface", "can0", "--listen-only", "--out", str(tmp_path), "--duration", "0.8"]) == 0
    timer.join()
    sender.shutdown()
    assert "frames: 1" in capsys.readouterr().out
    assert "can0 123#01" in next(tmp_path.glob("*.log")).read_text()


def test_sim_command(monkeypatch, capsys):
    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    c, d = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    monkeypatch.setattr(logger_commands, "open_sim_sockets", lambda iface: (a, c))
    monkeypatch.setattr(cli_support.signal, "signal", lambda *a: None)
    b.send(b"\x01\x05")
    assert cli.main(["sim", "--duration", "0.3"]) == 0
    assert b.recv(100) == b"\x41\x05\x3c"
    assert "requests handled: 1" in capsys.readouterr().out
    b.close()
    d.close()


def test_sim_refused(capsys, monkeypatch):
    monkeypatch.setattr("dcipher.logger.sim.iface_kind", lambda iface: "can")
    assert cli.main(["sim", "--iface", "can0"]) == 2
    assert "vcan only" in capsys.readouterr().err


def test_stop_on_signals_handler(monkeypatch):
    handlers = {}
    monkeypatch.setattr(cli_support.signal, "signal", handlers.__setitem__)
    stop = threading.Event()
    cli_support.stop_on_signals(stop)
    handlers[cli_support.signal.SIGTERM](cli_support.signal.SIGTERM, None)
    assert stop.is_set()


def test_identify_with_simulated_ecu(monkeypatch, tmp_path, capsys):
    channel = f"ident-{id(tmp_path)}"
    link = FakeEcuLink(channel)
    real_bus = can.Bus
    monkeypatch.setattr(logger_commands, "iface_kind", lambda iface: "vcan")
    monkeypatch.setattr(logger_commands, "open_isotp_socket", lambda *a: link.tester)
    monkeypatch.setattr(logger_commands.can, "Bus", lambda **kw: real_bus(interface="virtual", channel=channel))
    monkeypatch.setattr(cli_support.signal, "signal", lambda *a: None)
    try:
        assert cli.main(["identify", "--out", str(tmp_path)]) == 0
    finally:
        link.close()
    out = capsys.readouterr().out
    assert "(identify)" in out and "== Identification ==" in out
    assert "F187 VehicleManufacturerSparePartNumber" in out and "SIM-0000000000" in out
    assert "refused NRC 31" in out
    assert "/s  missed" not in out  # no polling loop
    con = sqlite3.connect(next(tmp_path.glob("*.sqlite")))
    assert con.execute("SELECT mode, vin FROM session").fetchone() == ("identify", "SIMULATEUR0000001")
    kinds = {k for (k,) in con.execute("SELECT kind FROM event")}
    assert {"vin", "calid", "ecu_name", "supported_pids", "uds_id", "uds_scan"} <= kinds
    assert con.execute("SELECT COUNT(*) FROM sample").fetchone()[0] == 0


def test_identify_refuses_real_bus(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(logger_commands, "iface_kind", lambda iface: "can")
    monkeypatch.setattr(logger_commands, "open_isotp_socket", lambda *a: pytest.fail("aucune émission sans l'option"))
    assert cli.main(["identify", "--iface", "can0", "--out", str(tmp_path)]) == 2
    assert "--transmit-on-real-bus" in capsys.readouterr().err


def test_resume_affiche_les_refus(capsys):
    defs = DefinitionsParser().parse(
        'version: "1"\necu: {tx_id: 0x7E0, rx_id: 0x7E8}\n'
        "signals:\n  - {name: a, uds_did: 0x2001, bytes: 1, formula: A}\n"
        "  - {name: b, obd_pid: 0x0C, bytes: 1, formula: A}\n"
    )
    stats = PollStats(
        per_signal={"a": SignalStats(requests=3, refused=3), "b": SignalStats(requests=2, answers=2)},
        started=0.0,
        ended=1.0,
    )

    class Rien:
        def print_counts(self):
            pass

    logger_commands._print_summary(defs, Rien(), stats)
    sortie = capsys.readouterr().out
    assert "missed 0/3  refused 3" in sortie
    assert "missed 0/2\n" in sortie


def test_trames_d_erreur_comptees_dans_le_resume(capsys):
    class Compteurs:
        frames, samples, events, error_frames = 3, 2, 1, 4

    Compteurs.db = Compteurs
    FrameRecorder.print_counts(Compteurs())
    assert capsys.readouterr().out == "frames: 3  samples: 2  events: 1\nerror frames: 4\n"
