"""Les tables du firmware autonome suivent definitions.yaml (seule source de l'interprétation)."""

import importlib.util
from pathlib import Path

FIRMWARE = Path(__file__).resolve().parents[2] / "firmware"


def generateur():
    spec = importlib.util.spec_from_file_location("gen_tables", FIRMWARE / "tools" / "gen_tables.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_poll_table_a_jour():
    gen = generateur()
    assert gen.OUT.read_text(encoding="utf-8") == gen.render(), "lancer firmware/tools/gen_tables.py"


def test_tables_contiennent_les_requetes_et_les_trames_decodees():
    texte = generateur().render()
    assert "{0x01, 0x0C, 500}, /* rpm */" in texte and "{0x22, 0x2806, 1000}, /* fuel_qty_mg */" in texte
    assert "{0x186, 100}" in texte and "{0x66A, 0}" in texte and "eco_request" not in texte


def test_capteur_inertiel_et_frein_gardes_a_100_ms():
    texte = generateur().render()
    assert "{0x12E, 100}, /* lat_g, long_g, yaw_rate */" in texte and "{0x352, 100}, /* brake_pressure */" in texte
    assert "{0x350, 100}, /* brake_switch, vehicle_minutes */" in texte  # la plus fine des deux cadences


def test_ecriture(tmp_path, monkeypatch, capsys):
    gen = generateur()
    monkeypatch.setattr(gen, "OUT", tmp_path / "t.h")
    assert gen.main() == 0 and (tmp_path / "t.h").read_text() == gen.render()
