"""banc/sonde_emission.py, against a simulated bridge: no hardware, no bus."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from dcipher.core.whitelist import ForbiddenRequest

CHEMIN = Path(__file__).resolve().parents[2] / "banc" / "sonde_emission.py"
spec = importlib.util.spec_from_file_location("sonde_emission", CHEMIN)
sonde = importlib.util.module_from_spec(spec)
sys.modules["sonde_emission"] = sonde
spec.loader.exec_module(sonde)


class PontSimule:
    """Answers slcan commands according to the given scenario."""

    def __init__(self, *, flags=0, reponses=None, refuse_ouverture=False, refuse_emission=False, muet_f=False):
        self.flags = flags
        self.reponses = reponses or {}
        self.refuse_ouverture = refuse_ouverture
        self.refuse_emission = refuse_emission
        self.muet_f = muet_f
        self.ecrit = []
        self.sortie = b""

    def write(self, donnees):
        for ligne in donnees.split(b"\r"):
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
                self.sortie += b"z\r" + self.reponses.get(ligne[1:4], b"")
        else:
            self.sortie += b"\r"

    def read(self, _taille):
        sortie, self.sortie = self.sortie, b""
        return sortie


def lancer(pont):
    return sonde.sonder(pont, attente_reponse=0.005, attente_commande=0.005)


def test_trame_requete_format_et_bourrage():
    assert sonde.trame_requete(0x7DF, bytes([0x01, 0x00])) == b"t7DF80201005555555555\r"


def test_trame_requete_refuse_service_interdit():
    with pytest.raises(ForbiddenRequest):
        sonde.trame_requete(0x7E0, bytes([0x04]))


def test_trame_requete_refuse_identifiant_interdit():
    with pytest.raises(ForbiddenRequest):
        sonde.trame_requete(0x123, bytes([0x01, 0x00]))


def test_seules_requetes_prevues_emises():
    pont = PontSimule()
    lancer(pont)
    emises = [ligne for ligne in pont.ecrit if ligne.startswith(b"t")]
    assert emises == [b"t7DF80201005555555555", b"t7E080201005555555555"]
    assert pont.ecrit[:3] == [b"C", b"S6", b"O"]


def test_reponse_detectee():
    pont = PontSimule(reponses={b"7DF": b"t7E87064100BE3EB811\r"})
    premier, second = lancer(pont)
    assert premier.reponses == [(0x7E8, "064100BE3EB811")]
    assert "response received" in sonde.verdict(premier)
    assert second.reponses == []


def test_trames_diffusees_comptees_sans_etre_des_reponses():
    pont = PontSimule(reponses={b"7DF": b"t12E8CA80077FE0FFFF00\r"})
    premier, _ = lancer(pont)
    assert premier.reponses == []
    assert premier.trames_vues == 1


def test_emission_sans_erreur_et_sans_reponse():
    resultats = lancer(PontSimule())
    assert all("nothing answers" in sonde.verdict(r) for r in resultats)


@pytest.mark.parametrize("flags", [sonde.FLAG_ERREUR_BUS, sonde.FLAG_PASSIF, sonde.FLAG_AVERTISSEMENT])
def test_erreur_de_bus_signalee(flags):
    resultats = lancer(PontSimule(flags=flags))
    assert all("not confirmed" in sonde.verdict(r) for r in resultats)


def test_reponse_prime_sur_les_indicateurs():
    pont = PontSimule(flags=0xC0, reponses={b"7E0": b"t7E88064100883BA017AA\r"})
    _, second = lancer(pont)
    assert second.flags == 0xC0
    assert "response received" in sonde.verdict(second)


def test_arbitrage_perdu_n_est_pas_une_erreur():
    resultats = lancer(PontSimule(flags=0x40))
    assert all("nothing answers" in sonde.verdict(r) for r in resultats)


def test_debordement_usb_non_confondu_avec_un_echec_d_emission():
    resultats = lancer(PontSimule(flags=sonde.FLAG_DEBORDEMENT))
    assert all("nothing answers" in sonde.verdict(r) for r in resultats)


def test_refus_du_pont():
    resultats = lancer(PontSimule(refuse_emission=True))
    assert all(not r.acceptee and "refused" in sonde.verdict(r) for r in resultats)


def test_etat_illisible():
    resultats = lancer(PontSimule(muet_f=True))
    assert all(r.flags is None and "unreadable" in sonde.verdict(r) for r in resultats)


def test_ouverture_refusee_n_emet_rien():
    pont = PontSimule(refuse_ouverture=True)
    with pytest.raises(RuntimeError):
        lancer(pont)
    assert not [ligne for ligne in pont.ecrit if ligne.startswith(b"t")]


def test_ligne_coupee_entre_deux_lectures():
    lecture = sonde.Lecture()
    lecture.absorber(b"t7E8")
    lecture.absorber(b"20641\rz\r")
    assert lecture.trames == [(0x7E8, "0641")]
    assert lecture.acceptes == 1


def test_afficher(capsys):
    sonde.afficher(
        [
            sonde.Resultat(0x7DF, True, 0, [(0x7E8, "0641")], 3),
            sonde.Resultat(0x7E0, False, None, [], 0),
        ]
    )
    sortie = capsys.readouterr().out
    assert "0x7DF" in sortie and "response 0x7E8" in sortie and "unreadable" in sortie


def test_can0_monte(tmp_path):
    assert not sonde.can0_monte(tmp_path)
    (tmp_path / "can0").mkdir()
    assert sonde.can0_monte(tmp_path)
