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


class Horloge:
    def __init__(self):
        self.t = 0.0
        self.pauses = []

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.pauses.append(seconds)
        self.t += seconds


class Client:
    def __init__(self, repondre, horloge=None):
        self.repondre = repondre
        self.horloge = horloge
        self.sent = []

    def request(self, payload, timeout):
        check_request(payload)
        self.sent.append(payload)
        if self.horloge:
            self.horloge.t += 0.01
        return self.repondre(payload)


def scan(repondre, horloge=None):
    h = horloge or Horloge()
    return scan_dids(Client(repondre, h), timeout=0.2, min_interval=0.05, clock=h, sleep=h.sleep)


def sim():
    ecu = SimulatedEcu()
    return lambda payload: ecu.respond(payload, 5.0)


def test_masques_attendus():
    assert len(MASK_DIDS) == 113 and all(d % 0x20 == 0 for d in MASK_DIDS)
    assert {0x2000, 0x22A0, 0x2400, 0xFEE0} <= MASK_SET


def test_inventaire_sur_le_simulateur():
    resultat = scan(sim())
    assert resultat.ident == {"diagnostic": "65", "fournisseur": "SIMBOSCH", "logiciel": "170B", "version": "7H00"}
    assert {0x2002, 0x2004, 0x2806, 0x242C, 0x22BD} <= resultat.announced
    assert not resultat.stopped and not resultat.silent and not resultat.refused
    assert len(resultat.masks) == len(MASK_DIDS)


def test_seules_des_lectures_sont_emises():
    client = Client(sim())
    scan_dids(client, timeout=0.2, min_interval=0, clock=lambda: 0.0, sleep=lambda s: None)
    assert client.sent and all(p[0] == 0x22 and len(p) == 3 for p in client.sent)


def test_cadence_respectee():
    h = Horloge()
    client = Client(sim(), h)
    scan_dids(client, timeout=0.2, min_interval=0.05, clock=h, sleep=h.sleep)
    assert h.pauses and all(p == pytest.approx(0.04) for p in h.pauses)


def test_arret_si_calculateur_muet():
    resultat = scan(lambda payload: None)
    assert "ignition" in resultat.stopped
    assert not resultat.masks


def test_silence_isole_ne_stoppe_pas():
    def repondre(payload):
        if payload == bytes([0x22, 0x20, 0x00]):
            return None
        return sim()(payload)

    resultat = scan(repondre)
    assert not resultat.stopped and 0x2000 in resultat.silent and 0x2020 in resultat.masks


def test_compte_des_silences_d_affilee():
    client = Client(lambda payload: None)
    scan_dids(client, timeout=0.2, min_interval=0, clock=lambda: 0.0, sleep=lambda s: None)
    assert len(client.sent) == 4 + MAX_SILENT


def test_refus_et_reponse_courte():
    def repondre(payload):
        did = payload[1] << 8 | payload[2]
        if did == 0xF194:
            return bytes([0x7F, 0x22, 0x31])
        if did == 0x2000:
            return bytes([0x62, 0x20, 0x00, 0x80])
        if did == 0x2020:
            return bytes([0x7F, 0x22, 0x31])
        return sim()(payload)

    resultat = scan(repondre)
    assert "logiciel" not in resultat.ident
    assert 0xF194 in resultat.refused and 0x2020 in resultat.refused
    assert 0x2000 not in resultat.masks


def test_rapport_et_aller_retour_json():
    resultat = DidScan(ident={"logiciel": "170B"}, masks={0x2000: "80000000"}, refused=[0x2020], stopped="stop")
    relu = DidScan.from_json(json.loads(json.dumps(resultat.to_json())))
    assert relu == resultat and relu.announced == {0x2001}
    texte = report(relu, {"x": 0x2001, "y": 0x2002})
    assert "diagnostic  : not read" in texte and "STOPPED: stop" in texte
    assert "x              2001 : advertised" in texte and "y              2002 : not advertised" in texte


def lecture(did):
    return {"sentbytes": f"22{did:04X}", "name": "DataRead.x"}


@pytest.fixture
def base(tmp_path):
    ident = {"diagnostic_version": "65", "supplier_code": "Bosch", "soft_version": "170B"}
    fichiers = {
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
    chemin = tmp_path / "base.zip"
    with zipfile.ZipFile(chemin, "w") as z:
        z.writestr("db.json", json.dumps(index))
        for nom, dids in fichiers.items():
            z.writestr(nom, json.dumps({"requests": [lecture(d) for d in dids] + [{"sentbytes": "2E20010000"}]}))
    return chemin


IDENT = {"diagnostic": "65", "fournisseur": "Bosch GmbH", "logiciel": "170B", "version": "7H00"}


def test_comparaison_correspondance_exacte_en_premier(base):
    resultat = DidScan(ident=IDENT, masks={0x2000: "C0000000"})  # 2001, 2002
    candidats = compare_with_base(resultat, base)
    assert [c.name for c in candidats] == ["exact.json", "proche.json", "loin.json"]
    assert candidats[0].exact and not candidats[1].exact
    proche = candidats[1]
    assert (proche.common, proche.only_ecu, proche.only_file, proche.gap) == (2, (), (), 0)
    loin = candidats[2]
    assert loin.only_ecu == (0x2002,) and loin.only_file == (0x2003, 0x2004)
    assert "EXACT exact.json" in compare_report(resultat, candidats)


def test_comparaison_sans_correspondance_exacte(base):
    resultat = DidScan(ident={**IDENT, "version": "7Z00"}, masks={0x2000: "C0000000"})
    candidats = compare_with_base(resultat, base)
    assert not any(c.exact for c in candidats)
    texte = compare_report(resultat, candidats, top=1)
    assert "NO exact match" in texte and "proche.json" in texte and "loin.json" not in texte


def test_comparaison_identite_incomplete(base):
    resultat = DidScan(ident={"logiciel": "170B"}, masks={0x2000: "C0000000"})
    assert not any(c.exact for c in compare_with_base(resultat, base))


def test_comparaison_aucun_fichier(base):
    resultat = DidScan(ident={**IDENT, "logiciel": "9999"})
    candidats = compare_with_base(resultat, base)
    assert candidats == []
    assert "0 file(s)" in compare_report(resultat, candidats)


def test_commande_dids(monkeypatch, tmp_path, capsys):
    class FauxClient:
        def __init__(self, sock, tx_id):
            self.ecu = SimulatedEcu()
            self.ferme = False

        def request(self, payload, timeout):
            check_request(payload)
            return self.ecu.respond(payload, 5.0)

        def close(self):
            self.ferme = True

    monkeypatch.setattr(logger_commands, "iface_kind", lambda iface: "vcan")
    monkeypatch.setattr(logger_commands, "open_isotp_socket", lambda *a: None)
    monkeypatch.setattr(logger_commands, "IsoTpClient", FauxClient)
    monkeypatch.setattr(
        logger_commands, "scan_dids", lambda client, **kw: scan_dids(client, timeout=0.2, min_interval=0)
    )
    assert cli.main(["dids", "--out", str(tmp_path)]) == 0
    sortie = capsys.readouterr().out
    assert "logiciel    : 170B" in sortie and "fuel_qty_mg" in sortie and "2806 : advertised" in sortie
    fichier = next(tmp_path.glob("*.dids.json"))
    assert json.loads(fichier.read_text())["ident"]["version"] == "7H00"


def test_commande_dids_refuse_le_bus_reel_sans_option(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(logger_commands, "iface_kind", lambda iface: "can")
    monkeypatch.setattr(logger_commands, "open_isotp_socket", lambda *a: pytest.fail("aucune émission sans l'option"))
    assert cli.main(["dids", "--iface", "can0", "--out", str(tmp_path)]) == 2
    assert "--transmit-on-real-bus" in capsys.readouterr().err


def test_commande_dids_compare(base, tmp_path, capsys):
    inventaire = tmp_path / "i.dids.json"
    inventaire.write_text(json.dumps(DidScan(ident=IDENT, masks={0x2000: "C0000000"}).to_json()))
    assert cli.main(["dids-compare", str(inventaire), str(base), "--top", "2"]) == 0
    assert "EXACT exact.json" in capsys.readouterr().out


def test_commande_dids_compare_fichier_invalide(tmp_path, capsys):
    mauvais = tmp_path / "x.json"
    mauvais.write_text("pas du json")
    faux_zip = tmp_path / "b.zip"
    faux_zip.write_text("non")
    assert cli.main(["dids-compare", str(mauvais), str(faux_zip)]) == 2
    assert "comparison failed" in capsys.readouterr().err
    mauvais.write_text(json.dumps({}))
    assert cli.main(["dids-compare", str(mauvais), str(faux_zip)]) == 2
