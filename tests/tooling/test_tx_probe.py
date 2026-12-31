"""bench/tx_probe.py, against a simulated bridge: no hardware, no bus."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from dcipher.domain.signals.whitelist import ForbiddenRequest

STATUS_PATH = Path(__file__).resolve().parents[2] / "bench" / "tx_probe.py"
spec = importlib.util.spec_from_file_location("tx_probe", STATUS_PATH)
probe_mod = importlib.util.module_from_spec(spec)
sys.modules["tx_probe"] = probe_mod
spec.loader.exec_module(probe_mod)


class SimulatedBridge:
    """Answers slcan commands according to the given scenario."""

    def __init__(self, *, flags=0, responses=None, refuse_opening=False, refuse_sending=False, muet_f=False):
        self.flags = flags
        self.responses = responses or {}
        self.refuse_opening = refuse_opening
        self.refuse_sending = refuse_sending
        self.muet_f = muet_f
        self.written = []
        self.output = b""

    def write(self, data):
        for line in data.split(b"\r"):
            if line:
                self.written.append(line)
                self._handle(line)

    def _handle(self, line):
        if line == b"O" and self.refuse_opening:
            self.output += b"\a"
        elif line == b"F":
            if not self.muet_f:
                self.output += b"F%02X\r" % self.flags
        elif line.startswith(b"t"):
            if self.refuse_sending:
                self.output += b"\a"
            else:
                self.output += b"z\r" + self.responses.get(line[1:4], b"")
        else:
            self.output += b"\r"

    def read(self, _size):
        output, self.output = self.output, b""
        return output


def run(bridge):
    return probe_mod.probe(bridge, response_wait=0.005, command_wait=0.005)


def test_the_request_frame_its_format_and_padding():
    assert probe_mod.request_frame(0x7DF, bytes([0x01, 0x00])) == b"t7DF80201005555555555\r"


def test_a_forbidden_service_is_refused():
    with pytest.raises(ForbiddenRequest):
        probe_mod.request_frame(0x7E0, bytes([0x04]))


def test_a_forbidden_identifier_is_refused():
    with pytest.raises(ForbiddenRequest):
        probe_mod.request_frame(0x123, bytes([0x01, 0x00]))


def test_only_the_planned_requests_are_sent():
    bridge = SimulatedBridge()
    run(bridge)
    sent = [line for line in bridge.written if line.startswith(b"t")]
    assert sent == [b"t7DF80201005555555555", b"t7E080201005555555555"]
    assert bridge.written[:3] == [b"C", b"S6", b"O"]


def test_an_answer_is_detected():
    bridge = SimulatedBridge(responses={b"7DF": b"t7E87064100BE3EB811\r"})
    first, second = run(bridge)
    assert first.responses == [(0x7E8, "064100BE3EB811")]
    assert "response received" in probe_mod.verdict(first)
    assert second.responses == []


def test_broadcast_frames_are_counted_and_are_no_answers():
    bridge = SimulatedBridge(responses={b"7DF": b"t12E8CA80077FE0FFFF00\r"})
    first, _ = run(bridge)
    assert first.responses == []
    assert first.frames_seen == 1


def test_sent_without_error_and_without_answer():
    results = run(SimulatedBridge())
    assert all("nothing answers" in probe_mod.verdict(r) for r in results)


@pytest.mark.parametrize("flags", [probe_mod.FLAG_BUS_ERROR, probe_mod.FLAG_PASSIVE, probe_mod.FLAG_WARNING])
def test_a_bus_error_is_reported(flags):
    results = run(SimulatedBridge(flags=flags))
    assert all("not confirmed" in probe_mod.verdict(r) for r in results)


def test_an_answer_wins_over_the_indicators():
    bridge = SimulatedBridge(flags=0xC0, responses={b"7E0": b"t7E88064100883BA017AA\r"})
    _, second = run(bridge)
    assert second.flags == 0xC0
    assert "response received" in probe_mod.verdict(second)


def test_a_lost_arbitration_is_no_error():
    results = run(SimulatedBridge(flags=0x40))
    assert all("nothing answers" in probe_mod.verdict(r) for r in results)


def test_a_usb_overflow_is_not_taken_for_a_failed_sending():
    results = run(SimulatedBridge(flags=probe_mod.FLAG_OVERRUN))
    assert all("nothing answers" in probe_mod.verdict(r) for r in results)


def test_the_bridge_refuses():
    results = run(SimulatedBridge(refuse_sending=True))
    assert all(not r.accepted and "refused" in probe_mod.verdict(r) for r in results)


def test_an_unreadable_state():
    results = run(SimulatedBridge(muet_f=True))
    assert all(r.flags is None and "unreadable" in probe_mod.verdict(r) for r in results)


def test_a_refused_opening_sends_nothing():
    bridge = SimulatedBridge(refuse_opening=True)
    with pytest.raises(RuntimeError):
        run(bridge)
    assert not [line for line in bridge.written if line.startswith(b"t")]


def test_a_line_cut_between_two_reads():
    reading = probe_mod.Reading()
    reading.absorb(b"t7E8")
    reading.absorb(b"20641\rz\r")
    assert reading.frames == [(0x7E8, "0641")]
    assert reading.accepted == 1


def test_the_verdict_is_printed(capsys):
    probe_mod.show(
        [
            probe_mod.Result(0x7DF, True, 0, [(0x7E8, "0641")], 3),
            probe_mod.Result(0x7E0, False, None, [], 0),
        ]
    )
    output = capsys.readouterr().out
    assert "0x7DF" in output and "response 0x7E8" in output and "unreadable" in output


def test_can0_is_up(tmp_path):
    assert not probe_mod.can0_up(tmp_path)
    (tmp_path / "can0").mkdir()
    assert probe_mod.can0_up(tmp_path)
