"""Generated firmware headers follow their Python source: poll list and decoding table (definitions.yaml, catalogue),
whitelist (whitelist.py)."""

import importlib.util
from pathlib import Path

from dcipher.core import whitelist
from dcipher.core.livetable import live_table, live_table_text
from dcipher.viewer.livekeys import dashboard_outputs

FIRMWARE = Path(__file__).resolve().parents[2] / "firmware"


def generateur():
    spec = importlib.util.spec_from_file_location("gen_tables", FIRMWARE / "tools" / "gen_tables.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_tables_a_jour():
    gen = generateur()
    for chemin, rendu in gen.OUTPUTS.items():
        assert chemin.read_text(encoding="utf-8") == rendu(), f"run firmware/tools/gen_tables.py ({chemin.name})"


def test_liste_de_secours_identique_a_celle_du_nas():
    texte = generateur().render()
    assert '    "dcipher-poll 1\\n" \\' in texte
    assert (
        '    "req 01 0B 500\\n" \\' in texte and '"req 01 0C ' not in texte and '    "req 22 2806 1000\\n" \\' in texte
    )
    assert '    "engine 186 0 2 2400\\n" \\' in texte and texte.rstrip().endswith('\\n"')


def test_fallback_decoding_table_is_the_nas_one(defs):
    rows = live_table_text(live_table(defs, dashboard_outputs())).splitlines()
    text = generateur().render_live()
    assert "#define LIVE_TABLE_DEFAULT \\\n" in text and rows[-1] == f"end {len(dashboard_outputs())}"
    assert all(f'    "{row}\\n"' in text for row in rows)


def test_ecriture(tmp_path, monkeypatch):
    gen = generateur()
    monkeypatch.setattr(gen, "OUTPUTS", {tmp_path / "t.h": gen.render, tmp_path / "w.h": gen.render_whitelist})
    assert gen.main() == 0 and (tmp_path / "t.h").read_text() == gen.render()
    assert (tmp_path / "w.h").read_text() == gen.render_whitelist()


def test_regles_de_la_garde_du_firmware():
    texte = generateur().render_whitelist()
    assert "#define SLCAN_WL_FUNCTIONAL_ID 0x7DFu" in texte and "#define SLCAN_WL_PHYSICAL_LAST 0x7E7u" in texte
    assert "{0x22, 3, 7, true}, /* UDS ReadDataByIdentifier */" in texte
    assert "0x2E" not in texte.split("SLCAN_WL_RULES")[1]


def test_le_corpus_couvre_chaque_service_et_longueur():
    cas = generateur().corpus()
    acceptes = {(i, p) for i, p, ok in cas if ok}
    assert {p[0] for _, p in acceptes} == set(whitelist.ALLOWED_SERVICES)
    assert all(p[0] not in whitelist.KNOWN_FORBIDDEN for _, p in acceptes)
    assert (0x7E0, bytes([0x22, 0xF1, 0x90])) in acceptes and (0x7E8, b"\x01\x0c") not in acceptes
    assert {len(p) for _, p, _ in cas} == set(range(1, whitelist.MAX_REQUEST_LEN + 2))
