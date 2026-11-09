"""firmware/tools/provision.py : validation des réglages et contenu de la partition NVS."""

import importlib.util
from pathlib import Path

import pytest

CHEMIN = Path(__file__).resolve().parents[2] / "firmware" / "tools" / "provision.py"
spec = importlib.util.spec_from_file_location("provision", CHEMIN)
provision = importlib.util.module_from_spec(spec)
spec.loader.exec_module(provision)

BASE = {"WIFI_SSID": "maison", "WIFI_PASS": "motdepasse", "INGEST_URL": "http://nas:30131", "INGEST_TOKEN": "t" * 40}


def test_reseau_unique_garde_les_cles_d_origine():
    provision.check(BASE)
    lignes = {r[0]: r[3] for r in provision.nvs_rows(BASE)}
    assert lignes["ssid"] == "maison" and lignes["pass"] == "motdepasse"
    assert "ssid1" not in lignes and lignes["poll"] == "0" and lignes["bench"] == "0"


def test_reseaux_supplementaires():
    valeurs = {**BASE, "WIFI_SSID_1": "b", "WIFI_PASS_1": "pb", "WIFI_SSID_3": "d", "WIFI_PASS_3": "pd"}
    provision.check(valeurs)
    lignes = {r[0]: r[3] for r in provision.nvs_rows(valeurs)}
    assert (lignes["ssid1"], lignes["pass1"], lignes["ssid3"], lignes["pass3"]) == ("b", "pb", "d", "pd")
    assert "ssid2" not in lignes


@pytest.mark.parametrize(
    ("ajout", "message"),
    [
        ({"WIFI_SSID_1": "b"}, "vont ensemble"),
        ({"WIFI_PASS_2": "p"}, "vont ensemble"),
        ({"WIFI_SSID_1": "x" * 33, "WIFI_PASS_1": "p"}, "trop long"),
        ({"WIFI_SSID_1": "b", "WIFI_PASS_1": "p" * 65}, "trop long"),
        ({"INGEST_TOKEN": "court"}, "trop court"),
        ({"INGEST_URL": "https://x"}, "INGEST_URL"),
        ({"POLL": "2"}, "POLL"),
        ({"WIFI_SSID": ""}, "manquant"),
        ({"WIFI_PASS": "p" * 65}, "trop long"),
    ],
)
def test_reglages_refuses(ajout, message):
    with pytest.raises(SystemExit, match=message):
        provision.check({**BASE, **ajout})


def test_droits_du_fichier(tmp_path):
    chemin = tmp_path / "board.env"
    chemin.write_text("# note\nA=1\nsans egal\n B = 2 \n")
    chemin.chmod(0o644)
    with pytest.raises(SystemExit, match="chmod 600"):
        provision.read_env(chemin)
    chemin.chmod(0o600)
    assert provision.read_env(chemin) == {"A": "1", "B": "2"}


DIRECT = {
    "HOTSPOT_SSID": "iPhone",
    "HOTSPOT_PASS": "secret12",
    "TS_AUTHKEY": "tskey-auth-x",
    "TS_URL": "http://100.1.2.3:30131",
}


def test_partage_de_connexion_ecrit_ses_quatre_cles():
    valeurs = {**BASE, **DIRECT}
    provision.check(valeurs)
    lignes = {r[0]: r[3] for r in provision.nvs_rows(valeurs)}
    assert (lignes["hs_ssid"], lignes["hs_pass"], lignes["ts_key"], lignes["ts_url"]) == tuple(DIRECT.values())


def test_sans_partage_aucune_cle():
    assert not {"hs_ssid", "hs_pass", "ts_key", "ts_url"} & {r[0] for r in provision.nvs_rows(BASE)}


@pytest.mark.parametrize(
    ("ajout", "message"),
    [
        ({"HOTSPOT_SSID": "iPhone"}, "vont ensemble"),
        ({**DIRECT, "TS_AUTHKEY": ""}, "vont ensemble"),
        ({**DIRECT, "HOTSPOT_SSID": "x" * 33}, "trop long"),
        ({**DIRECT, "TS_AUTHKEY": "k" * 128}, "trop long"),
        ({**DIRECT, "TS_URL": "https://100.1.2.3"}, "TS_URL"),
    ],
)
def test_partage_mal_regle_refuse(ajout, message):
    with pytest.raises(SystemExit, match=message):
        provision.check({**BASE, **ajout})
