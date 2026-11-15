"""La liste d'interrogation de secours du firmware suit definitions.yaml (seule source de l'interprétation)."""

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


def test_liste_de_secours_identique_a_celle_du_nas():
    texte = generateur().render()
    assert '    "dcipher-poll 1\\n" \\' in texte
    assert '    "req 01 0C 500\\n" \\' in texte and '    "req 22 2806 1000\\n" \\' in texte
    assert '    "engine 186 0 2 2400\\n" \\' in texte and texte.rstrip().endswith('\\n"')


def test_ecriture(tmp_path, monkeypatch, capsys):
    gen = generateur()
    monkeypatch.setattr(gen, "OUT", tmp_path / "t.h")
    assert gen.main() == 0 and (tmp_path / "t.h").read_text() == gen.render()
