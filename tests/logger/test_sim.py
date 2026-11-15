import socket
import threading

import pytest

from dcipher.core.decoder import Decoder, supported_pids
from dcipher.logger.sim import SIM_VIN, SimulatedEcu, SimulatorRefused, open_sim_sockets, serve


def test_responses_decode(defs):
    ecu = SimulatedEcu()
    dec = Decoder(defs)
    values = {}
    for s in defs.signals:
        samples, events = dec.decode(0, ecu.respond(s.request, 5.0))
        assert events == [], s.name
        values.update({x.signal: x.value for x in samples})
    assert 700 < values["rpm"] < 2900
    assert values["coolant"] == 25.0
    assert values["battery"] == 14.1
    assert values["boost_kpa"] >= 0


def test_supported_chain():
    ecu = SimulatedEcu()
    pids = supported_pids(0x00, bytes(ecu.supported_mask(0x00)))
    assert 0x0C in pids and 0x20 in pids  # chained to 0x20
    pids40 = supported_pids(0x40, bytes(ecu.supported_mask(0x40)))
    assert 0x5E in pids40 and 0x60 not in pids40


def test_other_services():
    ecu = SimulatedEcu()
    assert ecu.respond(b"", 0) is None
    assert ecu.respond(b"\x09\x02", 0)[3:].decode() == SIM_VIN
    assert ecu.respond(b"\x09\x0a", 0)[:3] == b"\x49\x0a\x01"
    assert ecu.respond(b"\x09\x04", 0)[:3] == b"\x49\x04\x01"
    assert ecu.respond(b"\x09\x08", 0) == b"\x7f\x09\x12"
    assert ecu.respond(b"\x03", 0) == b"\x43\x00"
    assert ecu.respond(b"\x22\xf1\x90", 0)[3:].decode() == SIM_VIN
    assert ecu.respond(b"\x22\x20\x01", 0)[:3] == b"\x62\x20\x01"
    assert ecu.respond(b"\x22\x12\x34", 0) == b"\x7f\x22\x31"
    assert ecu.respond(b"\x01\x0a", 0) == b"\x7f\x01\x12"
    assert ecu.respond(b"\x2e\x00\x00", 0) == b"\x7f\x2e\x11"
    assert ecu.respond(b"\x01\x0c\x0d", 0)[0:2] == b"\x41\x0c"


def test_serve_over_socketpairs():
    phys_ecu, phys_tester = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    func_ecu, func_tester = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    stop = threading.Event()
    result = {}
    t = threading.Thread(target=lambda: result.update(n=serve(phys_ecu, func_ecu, SimulatedEcu(), stop, lambda: 0.0)))
    t.start()
    phys_tester.send(b"\x01\x05")
    assert phys_tester.recv(100) == b"\x41\x05\x3c"
    func_tester.send(b"\x09\x02")
    assert phys_tester.recv(100)[:2] == b"\x49\x02"  # answer through the physical socket
    stop.set()
    t.join()
    assert result["n"] == 2
    for s in (phys_ecu, phys_tester, func_ecu, func_tester):
        s.close()


def test_refused_outside_vcan():
    with pytest.raises(SimulatorRefused, match="vcan only"):
        open_sim_sockets("can0", kind=lambda iface: "can")
