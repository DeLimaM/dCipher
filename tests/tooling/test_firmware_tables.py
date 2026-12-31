"""Generated firmware headers follow their Python source: poll list and decoding table (definitions.yaml, catalogue),
whitelist (whitelist.py)."""

import importlib.util
from pathlib import Path

from dcipher.domain.boardtables.live_table import dashboard_table
from dcipher.domain.signals import whitelist

FIRMWARE = Path(__file__).resolve().parents[2] / "firmware"


def generator():
    spec = importlib.util.spec_from_file_location("gen_tables", FIRMWARE / "tools" / "gen_tables.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_tables_are_up_to_date():
    tool = generator()
    for path, rendered in tool.OUTPUTS.items():
        assert path.read_text(encoding="utf-8") == rendered(), f"run firmware/tools/gen_tables.py ({path.name})"


def test_the_fallback_list_is_that_of_the_nas():
    text = generator().render()
    assert '    "dcipher-poll 1\\n" \\' in text
    assert '    "req 22 2401 56\\n" \\' in text and '"req 01 0B ' not in text and '"req 22 2806 ' not in text
    assert '    "engine 186 0 2 2400\\n" \\' in text and text.rstrip().endswith('\\n"')


def test_fallback_decoding_table_is_the_nas_one(defs):
    table = dashboard_table(defs)
    rows = table.to_text().splitlines()
    text = generator().render_live()
    assert "#define LIVE_TABLE_DEFAULT \\\n" in text and rows[-1] == f"end {len(table.outputs)}"
    assert all(f'    "{row}\\n"' in text for row in rows)


def test_writing_the_tables(tmp_path, monkeypatch):
    tool = generator()
    monkeypatch.setattr(tool, "OUTPUTS", {tmp_path / "t.h": tool.render, tmp_path / "w.h": tool.render_whitelist})
    assert tool.main() == 0 and (tmp_path / "t.h").read_text() == tool.render()
    assert (tmp_path / "w.h").read_text() == tool.render_whitelist()


def test_the_rules_of_the_firmware_guard():
    text = generator().render_whitelist()
    assert "#define SLCAN_WL_FUNCTIONAL_ID 0x7DFu" in text and "#define SLCAN_WL_PHYSICAL_LAST 0x7E7u" in text
    assert "{0x22, 3, 7, true}, /* UDS ReadDataByIdentifier */" in text
    assert "0x2E" not in text.split("SLCAN_WL_RULES")[1]


def test_the_corpus_covers_every_service_and_length():
    case = generator().corpus()
    accepted = {(i, p) for i, p, ok in case if ok}
    assert {p[0] for _, p in accepted} == set(whitelist.ALLOWED_SERVICES)
    assert all(p[0] not in whitelist.KNOWN_FORBIDDEN for _, p in accepted)
    assert (0x7E0, bytes([0x22, 0xF1, 0x90])) in accepted and (0x7E8, b"\x01\x0c") not in accepted
    assert {len(p) for _, p, _ in case} == set(range(1, whitelist.MAX_REQUEST_LEN + 2))
