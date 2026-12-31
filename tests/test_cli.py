import socket
import threading

import can
import pytest
from conftest import segment
from tripdata import SHORT_DRIVE, recording

from dcipher import cli, stop_signal
from dcipher.domain.recording import TripFrame
from dcipher.infrastructure.candump import write_log
from dcipher.infrastructure.definitions import parse_definitions
from dcipher.infrastructure.tripfile import TripFile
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


def trip_of(folder):
    """The only trip of the folder, once `build` has made it."""
    assert cli.main(["build", "--out", str(folder)]) == 0
    (path,) = folder.glob("*.trip")
    return TripFile(path)


def write_laptop_log(path, start=1730000000.0):
    ecu, records, ts = SimulatedEcu(), [], start
    for request in [b"\x09\x02", b"\x01\x0c", b"\x01\x0d", b"\x01\x0b", b"\x01\x33", b"\x01\x5e"]:
        records += [(ts, TripFrame(0, 0x7E0, data)) for data in segment(request)]
        for data in segment(ecu.respond(request, 3.0)):
            ts += 0.001
            records.append((ts, TripFrame(0, 0x7E8, data)))
    with path.open("w") as out:
        write_log(out, records, "vcan0")


def test_build_makes_the_trips_that_are_missing(tmp_path, capsys):
    write_laptop_log(tmp_path / "20241027T033320Z.log")
    trip = trip_of(tmp_path)
    assert capsys.readouterr().out.startswith("20241027T033320Z: ")
    assert trip.head().description.started == "2024-10-27T03:33:20.000+00:00"
    content = trip.content()
    assert {"map_kpa", "baro_kpa", "boost_kpa", "fuel_rate"} <= set(content.samples)
    assert not {"rpm", "speed"} & set(content.samples)  # answered by the simulator, no longer defined: the bus has them
    assert ("vin", "SIMULATEUR0000001") in {(event.kind, event.detail) for event in content.events}
    assert cli.main(["build", "--out", str(tmp_path)]) == 0
    assert capsys.readouterr().out == ""  # up to date: nothing to do


def test_candump_prints_a_recording_of_the_board(tmp_path, capsys):
    (tmp_path / "20270115T080000Z.bin").write_bytes(recording(SHORT_DRIVE))
    assert cli.main(["candump", str(tmp_path / "20270115T080000Z.bin")]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[1] == "(1800000000.000000) can0 354#0FA0" and lines[4] == "# (1800000000.250000) rx_overrun 02000000"


@pytest.mark.parametrize(("content", "message"), [(None, "no recording"), (b"x" * 60, "signature missing")])
def test_candump_refuses_what_is_not_a_recording(tmp_path, capsys, content, message):
    path = tmp_path / "20270115T080000Z.bin"
    if content is not None:
        path.write_bytes(content)
    assert cli.main(["candump", str(path)]) == 2
    assert message in capsys.readouterr().err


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
    monkeypatch.setattr(stop_signal.signal, "signal", lambda *a: None)
    try:
        assert cli.main(["record", "--out", str(tmp_path), "--duration", "1.5"]) == 0
    finally:
        link.close()
    out = capsys.readouterr().out
    assert "boost_mbar" in out and "rpm " not in out and "missed 0/" in out
    log = next(tmp_path.glob("*.log"))
    assert log.read_text().count("vcan0 7E0#") >= 10
    trip = trip_of(tmp_path).content()
    assert ("vin", "SIMULATEUR0000001") in {(event.kind, event.detail) for event in trip.events}
    assert len(trip.samples["boost_mbar"][0]) >= 2


def test_record_listen_only(monkeypatch, tmp_path, capsys):
    channel = f"listen-{id(tmp_path)}"
    real_bus = can.Bus
    monkeypatch.setattr(logger_commands, "iface_kind", lambda iface: "can")
    monkeypatch.setattr(logger_commands.can, "Bus", lambda **kw: real_bus(interface="virtual", channel=channel))
    monkeypatch.setattr(stop_signal.signal, "signal", lambda *a: None)
    monkeypatch.setattr(
        logger_commands, "open_isotp_socket", lambda *a: pytest.fail("nothing is sent in listen-only mode")
    )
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
    monkeypatch.setattr(stop_signal.signal, "signal", lambda *a: None)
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
    monkeypatch.setattr(stop_signal.signal, "signal", handlers.__setitem__)
    stop = threading.Event()
    stop_signal.stop_on_signals(stop)
    handlers[stop_signal.signal.SIGTERM](stop_signal.signal.SIGTERM, None)
    assert stop.is_set()


def test_identify_with_simulated_ecu(monkeypatch, tmp_path, capsys):
    channel = f"ident-{id(tmp_path)}"
    link = FakeEcuLink(channel)
    real_bus = can.Bus
    monkeypatch.setattr(logger_commands, "iface_kind", lambda iface: "vcan")
    monkeypatch.setattr(logger_commands, "open_isotp_socket", lambda *a: link.tester)
    monkeypatch.setattr(logger_commands.can, "Bus", lambda **kw: real_bus(interface="virtual", channel=channel))
    monkeypatch.setattr(stop_signal.signal, "signal", lambda *a: None)
    try:
        assert cli.main(["identify", "--out", str(tmp_path)]) == 0
    finally:
        link.close()
    out = capsys.readouterr().out
    assert "(identify)" in out and "== Identification ==" in out
    assert "F187 VehicleManufacturerSparePartNumber" in out and "SIM-0000000000" in out
    assert "refused NRC 31" in out
    assert "/s  missed" not in out  # no polling loop
    trip = trip_of(tmp_path).content()
    assert {"vin", "calid", "ecu_name", "supported_pids", "uds_id", "uds_scan"} <= {event.kind for event in trip.events}
    assert trip.samples == {}


def test_identify_refuses_real_bus(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(logger_commands, "iface_kind", lambda iface: "can")
    monkeypatch.setattr(
        logger_commands, "open_isotp_socket", lambda *a: pytest.fail("nothing is sent without the option")
    )
    assert cli.main(["identify", "--iface", "can0", "--out", str(tmp_path)]) == 2
    assert "--transmit-on-real-bus" in capsys.readouterr().err


def test_the_summary_shows_the_refusals(capsys):
    defs = parse_definitions(
        'version: "1"\necu: {tx_id: 0x7E0, rx_id: 0x7E8}\n'
        "signals:\n  - {name: a, uds_did: 0x2001, bytes: 1, formula: A}\n"
        "  - {name: b, obd_pid: 0x0C, bytes: 1, formula: A}\n"
    )
    stats = PollStats(
        per_signal={"a": SignalStats(requests=3, refused=3), "b": SignalStats(requests=2, answers=2)},
        started=0.0,
        ended=1.0,
    )

    class Nothing:
        def print_counts(self):
            pass

    logger_commands._print_summary(defs, Nothing(), stats)
    output = capsys.readouterr().out
    assert "missed 0/3  refused 3" in output
    assert "missed 0/2\n" in output
