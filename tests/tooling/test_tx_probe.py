"""bench/tx_probe.py, against a simulated bridge: no hardware, no bus."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from dcipher.domain.signals.forbidden_request import ForbiddenRequest

CHEMIN = Path(__file__).resolve().parents[2] / "bench" / "tx_probe.py"
spec = importlib.util.spec_from_file_location("tx_probe", CHEMIN)
probe_mod = importlib.util.module_from_spec(spec)
sys.modules["tx_probe"] = probe_mod
spec.loader.exec_module(probe_mod)


class PontSimule:
    """Answers slcan commands according to the given scenario."""

    def __init__(self, *, flags=0, responses=None, refuse_ouverture=False, refuse_emission=False, muet_f=False):
        self.flags = flags
        self.responses = responses or {}
        self.refuse_ouverture = refuse_ouverture
        self.refuse_emission = refuse_emission
        self.muet_f = muet_f
        self.ecrit = []
        self.sortie = b""

    def write(self, data):
        for ligne in data.split(b"\r"):
            if ligne:
                self.ecrit.append(ligne)
                self._traiter(ligne)

    def _traiter(self, ligne):
        if ligne == b"O" and self.refuse_ouverture:
            self.sortie += b"\a"
        elif ligne == b"F":
            if not self.muet_f:
                self.sortie += b"F%02X\r" % self.flags
        elif ligne.startswith(b"t"):
            if self.refuse_emission:
                self.sortie += b"\a"
            else:
                self.sortie += b"z\r" + self.responses.get(ligne[1:4], b"")
        else:
            self.sortie += b"\r"

    def read(self, _taille):
        sortie, self.sortie = self.sortie, b""
        return sortie


def lancer(pont):
    return probe_mod.probe(pont, response_wait=0.005, command_wait=0.005)


def test_trame_requete_format_et_bourrage():
    assert probe_mod.request_frame(0x7DF, bytes([0x01, 0x00])) == b"t7DF80201005555555555\r"


def test_trame_requete_refuse_service_interdit():
    with pytest.raises(ForbiddenRequest):
        probe_mod.request_frame(0x7E0, bytes([0x04]))


def test_trame_requete_refuse_identifiant_interdit():
    with pytest.raises(ForbiddenRequest):
        probe_mod.request_frame(0x123, bytes([0x01, 0x00]))


def test_seules_requetes_prevues_emises():
    pont = PontSimule()
    lancer(pont)
    emises = [ligne for ligne in pont.ecrit if ligne.startswith(b"t")]
    assert emises == [b"t7DF80201005555555555", b"t7E080201005555555555"]
    assert pont.ecrit[:3] == [b"C", b"S6", b"O"]


def test_reponse_detectee():
    pont = PontSimule(responses={b"7DF": b"t7E87064100BE3EB811\r"})
    premier, second = lancer(pont)
    assert premier.responses == [(0x7E8, "064100BE3EB811")]
    assert "response received" in probe_mod.verdict(premier)
    assert second.responses == []


def test_trames_diffusees_comptees_sans_etre_des_reponses():
    pont = PontSimule(responses={b"7DF": b"t12E8CA80077FE0FFFF00\r"})
    premier, _ = lancer(pont)
    assert premier.responses == []
    assert premier.frames_seen == 1


def test_emission_sans_erreur_et_sans_reponse():
    results = lancer(PontSimule())
    assert all("nothing answers" in probe_mod.verdict(r) for r in results)


@pytest.mark.parametrize("flags", [probe_mod.FLAG_BUS_ERROR, probe_mod.FLAG_PASSIVE, probe_mod.FLAG_WARNING])
def test_erreur_de_bus_signalee(flags):
    results = lancer(PontSimule(flags=flags))
    assert all("not confirmed" in probe_mod.verdict(r) for r in results)


def test_reponse_prime_sur_les_indicateurs():
    pont = PontSimule(flags=0xC0, responses={b"7E0": b"t7E88064100883BA017AA\r"})
    _, second = lancer(pont)
    assert second.flags == 0xC0
    assert "response received" in probe_mod.verdict(second)


def test_arbitrage_perdu_n_est_pas_une_erreur():
    results = lancer(PontSimule(flags=0x40))
    assert all("nothing answers" in probe_mod.verdict(r) for r in results)


def test_debordement_usb_non_confondu_avec_un_echec_d_emission():
    results = lancer(PontSimule(flags=probe_mod.FLAG_OVERRUN))
    assert all("nothing answers" in probe_mod.verdict(r) for r in results)


def test_refus_du_pont():
    results = lancer(PontSimule(refuse_emission=True))
    assert all(not r.accepted and "refused" in probe_mod.verdict(r) for r in results)


def test_etat_illisible():
    results = lancer(PontSimule(muet_f=True))
    assert all(r.flags is None and "unreadable" in probe_mod.verdict(r) for r in results)


def test_ouverture_refusee_n_emet_rien():
    pont = PontSimule(refuse_ouverture=True)
    with pytest.raises(RuntimeError):
        lancer(pont)
    assert not [ligne for ligne in pont.ecrit if ligne.startswith(b"t")]


def test_ligne_coupee_entre_deux_lectures():
    reading = probe_mod.Reading()
    reading.absorb(b"t7E8")
    reading.absorb(b"20641\rz\r")
    assert reading.frames == [(0x7E8, "0641")]
    assert reading.accepted == 1


def test_afficher(capsys):
    probe_mod.show(
        [
            probe_mod.Result(0x7DF, True, 0, [(0x7E8, "0641")], 3),
            probe_mod.Result(0x7E0, False, None, [], 0),
        ]
    )
    sortie = capsys.readouterr().out
    assert "0x7DF" in sortie and "response 0x7E8" in sortie and "unreadable" in sortie


def test_can0_monte(tmp_path):
    assert not probe_mod.can0_up(tmp_path)
    (tmp_path / "can0").mkdir()
    assert probe_mod.can0_up(tmp_path)
