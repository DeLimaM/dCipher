import json
import zipfile

import pytest

from dcipher import cli
from dcipher.domain.signals.whitelist import check_request
from dcipher.logger import commands as logger_commands
from dcipher.logger.dids import (
    MASK_DIDS,
    MASK_SET,
    MAX_SILENT,
    DidScan,
    compare_report,
    compare_with_base,
    report,
    scan_dids,
)
from dcipher.logger.sim import SimulatedEcu


class TickingClock:
    def __init__(self):
        self.t = 0.0
        self.pauses = []

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.pauses.append(seconds)
        self.t += seconds


class Client:
    def __init__(self, answer, ticking=None):
        self.answer = answer
        self.ticking = ticking
        self.sent = []

    def request(self, payload, timeout):
        check_request(payload)
        self.sent.append(payload)
        if self.ticking:
            self.ticking.t += 0.01
        return self.answer(payload)


def scan(answer, ticking=None):
    h = ticking or TickingClock()
    return scan_dids(Client(answer, h), timeout=0.2, min_interval=0.05, clock=h, sleep=h.sleep)


def sim():
    ecu = SimulatedEcu()
    return lambda payload: ecu.respond(payload, 5.0)


def test_expected_masks():
    assert len(MASK_DIDS) == 113 and all(d % 0x20 == 0 for d in MASK_DIDS)
    assert {0x2000, 0x22A0, 0x2400, 0xFEE0} <= MASK_SET


def test_an_inventory_of_the_simulator():
    result = scan(sim())
    assert result.ident == {"diagnostic": "65", "fournisseur": "SIMBOSCH", "logiciel": "170B", "version": "7H00"}
    assert {0x2002, 0x2004, 0x2806, 0x242C, 0x22BD} <= result.announced
    assert not result.stopped and not result.silent and not result.refused
    assert len(result.masks) == len(MASK_DIDS)


def test_only_reads_are_sent():
    client = Client(sim())
    scan_dids(client, timeout=0.2, min_interval=0, clock=lambda: 0.0, sleep=lambda s: None)
    assert client.sent and all(p[0] == 0x22 and len(p) == 3 for p in client.sent)


def test_the_rate_is_respected():
    h = TickingClock()
    client = Client(sim(), h)
    scan_dids(client, timeout=0.2, min_interval=0.05, clock=h, sleep=h.sleep)
    assert h.pauses and all(p == pytest.approx(0.04) for p in h.pauses)


def test_the_scan_stops_if_the_engine_computer_is_silent():
    result = scan(lambda payload: None)
    assert "ignition" in result.stopped
    assert not result.masks


def test_one_silence_does_not_stop_the_scan():
    def answer(payload):
        if payload == bytes([0x22, 0x20, 0x00]):
            return None
        return sim()(payload)

    result = scan(answer)
    assert not result.stopped and 0x2000 in result.silent and 0x2020 in result.masks


def test_silences_in_a_row_are_counted():
    client = Client(lambda payload: None)
    scan_dids(client, timeout=0.2, min_interval=0, clock=lambda: 0.0, sleep=lambda s: None)
    assert len(client.sent) == 4 + MAX_SILENT


def test_refusals_and_a_short_answer():
    def answer(payload):
        did = payload[1] << 8 | payload[2]
        if did == 0xF194:
            return bytes([0x7F, 0x22, 0x31])
        if did == 0x2000:
            return bytes([0x62, 0x20, 0x00, 0x80])
        if did == 0x2020:
            return bytes([0x7F, 0x22, 0x31])
        return sim()(payload)

    result = scan(answer)
    assert "logiciel" not in result.ident
    assert 0xF194 in result.refused and 0x2020 in result.refused
    assert 0x2000 not in result.masks


def test_the_report_and_its_json_form():
    result = DidScan(ident={"logiciel": "170B"}, masks={0x2000: "80000000"}, refused=[0x2020], stopped="stop")
    reread = DidScan.from_json(json.loads(json.dumps(result.to_json())))
    assert reread == result and reread.announced == {0x2001}
    text = report(reread, {"x": 0x2001, "y": 0x2002})
    assert "diagnostic  : not read" in text and "STOPPED: stop" in text
    assert "x              2001 : advertised" in text and "y              2002 : not advertised" in text


def reading(did):
    return {"sentbytes": f"22{did:04X}", "name": "DataRead.x"}


@pytest.fixture
def base(tmp_path):
    ident = {"diagnostic_version": "65", "supplier_code": "Bosch", "soft_version": "170B"}
    files = {
        "proche.json": [0x2001, 0x2002, 0x2000],
        "loin.json": [0x2001, 0x2003, 0x2004],
        "exact.json": [0x2009],
        "autre.json": [0x2001],
    }
    index = {
        "proche.json": {"autoidents": [{**ident, "version": "7J00"}], "projects": ["x52"]},
        "loin.json": {"autoidents": [{**ident, "version": "7D00"}], "projects": []},
        "exact.json": {"autoidents": [{**ident, "version": "7H00"}], "projects": []},
        "autre.json": {"autoidents": [{**ident, "soft_version": "170C", "version": "7H00"}], "projects": []},
    }
    path = tmp_path / "base.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("db.json", json.dumps(index))
        for name, dids in files.items():
            z.writestr(name, json.dumps({"requests": [reading(d) for d in dids] + [{"sentbytes": "2E20010000"}]}))
    return path


IDENT = {"diagnostic": "65", "fournisseur": "Bosch GmbH", "logiciel": "170B", "version": "7H00"}


def test_an_exact_match_comes_first(base):
    result = DidScan(ident=IDENT, masks={0x2000: "C0000000"})  # 2001, 2002
    candidates = compare_with_base(result, base)
    assert [c.name for c in candidates] == ["exact.json", "proche.json", "loin.json"]
    assert candidates[0].exact and not candidates[1].exact
    near_one = candidates[1]
    assert (near_one.common, near_one.only_ecu, near_one.only_file, near_one.gap) == (2, (), (), 0)
    far = candidates[2]
    assert far.only_ecu == (0x2002,) and far.only_file == (0x2003, 0x2004)
    assert "EXACT exact.json" in compare_report(result, candidates)


def test_a_comparison_without_an_exact_match(base):
    result = DidScan(ident={**IDENT, "version": "7Z00"}, masks={0x2000: "C0000000"})
    candidates = compare_with_base(result, base)
    assert not any(c.exact for c in candidates)
    text = compare_report(result, candidates, top=1)
    assert "NO exact match" in text and "proche.json" in text and "loin.json" not in text


def test_a_comparison_with_an_incomplete_identity(base):
    result = DidScan(ident={"logiciel": "170B"}, masks={0x2000: "C0000000"})
    assert not any(c.exact for c in compare_with_base(result, base))


def test_a_comparison_without_any_file(base):
    result = DidScan(ident={**IDENT, "logiciel": "9999"})
    candidates = compare_with_base(result, base)
    assert candidates == []
    assert "0 file(s)" in compare_report(result, candidates)


def test_the_dids_command(monkeypatch, tmp_path, capsys):
    class FakeClient:
        def __init__(self, sock, tx_id):
            self.ecu = SimulatedEcu()
            self.closes = False

        def request(self, payload, timeout):
            check_request(payload)
            return self.ecu.respond(payload, 5.0)

        def close(self):
            self.closes = True

    monkeypatch.setattr(logger_commands, "iface_kind", lambda iface: "vcan")
    monkeypatch.setattr(logger_commands, "open_isotp_socket", lambda *a: None)
    monkeypatch.setattr(logger_commands, "IsoTpClient", FakeClient)
    monkeypatch.setattr(
        logger_commands, "scan_dids", lambda client, **kw: scan_dids(client, timeout=0.2, min_interval=0)
    )
    assert cli.main(["dids", "--out", str(tmp_path)]) == 0
    output = capsys.readouterr().out
    assert "logiciel    : 170B" in output and "fuel_qty_mg" in output and "2806 : advertised" in output
    path = next(tmp_path.glob("*.dids.json"))
    assert json.loads(path.read_text())["ident"]["version"] == "7H00"


def test_the_dids_command_refuses_the_real_bus_without_the_option(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(logger_commands, "iface_kind", lambda iface: "can")
    monkeypatch.setattr(
        logger_commands, "open_isotp_socket", lambda *a: pytest.fail("nothing is sent without the option")
    )
    assert cli.main(["dids", "--iface", "can0", "--out", str(tmp_path)]) == 2
    assert "--transmit-on-real-bus" in capsys.readouterr().err


def test_the_dids_command_compares(base, tmp_path, capsys):
    inventory = tmp_path / "i.dids.json"
    inventory.write_text(json.dumps(DidScan(ident=IDENT, masks={0x2000: "C0000000"}).to_json()))
    assert cli.main(["dids-compare", str(inventory), str(base), "--top", "2"]) == 0
    assert "EXACT exact.json" in capsys.readouterr().out


def test_the_dids_command_refuses_an_invalid_file(tmp_path, capsys):
    wrong = tmp_path / "x.json"
    wrong.write_text("not json")
    fake_zip = tmp_path / "b.zip"
    fake_zip.write_text("non")
    assert cli.main(["dids-compare", str(wrong), str(fake_zip)]) == 2
    assert "comparison failed" in capsys.readouterr().err
    wrong.write_text(json.dumps({}))
    assert cli.main(["dids-compare", str(wrong), str(fake_zip)]) == 2
