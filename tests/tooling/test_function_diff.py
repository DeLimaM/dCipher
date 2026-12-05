"""firmware/tools/function_diff.py: what only moves or changes encoding is unchanged, an instruction is a change."""

import importlib.util
import json
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[2] / "firmware" / "tools" / "function_diff.py"
spec = importlib.util.spec_from_file_location("function_diff", TOOL)
assert spec is not None and spec.loader is not None
function_diff = importlib.util.module_from_spec(spec)
spec.loader.exec_module(function_diff)

DISASSEMBLY = """
In archive libmain.a:

board.c.obj:     file format elf32-xtensa-le


Disassembly of section .literal.board_init:

00000000 <.literal.board_init>:
	...

Disassembly of section .text.board_init:

00000000 <board_init>:
   0:\tentry\ta1, 32
   3:\tl32r\ta8, fffc0004 <board_init+0xfffc0004>
\t\t\t3: R_XTENSA_SLOT0_OP\t.literal.board_init
   6:\tmov.n\ta10, a2
   8:\tbeqz.n\ta10, e <board_init+0xe>
\t\t\t8: R_XTENSA_SLOT0_OP\t.text.board_init+0xe
   a:\tcallx8\ta8
   d:\t.byte\t00
   e:\tretw.n
"""

CONTENTS = """
In archive libmain.a:

board.c.obj:     file format elf32-xtensa-le

Contents of section .rodata.board_init.str1.4:
 0000 77696361 6e00                        wican.
Contents of section .debug_line:
 0000 01020304                             ....
"""

RELOCATIONS = """
In archive libmain.a:

board.c.obj:     file format elf32-xtensa-le

RELOCATION RECORDS FOR [.literal.board_init]:
OFFSET   TYPE              VALUE
00000000 R_XTENSA_32       am_cfg+0x00000380
"""


def test_padding_and_wide_encodings_do_not_count():
    padded = (
        DISASSEMBLY.replace("   d:\t.byte\t00\n   e:\tretw.n", "   d:\t.byte\t00\n   e:\t.byte\t00\n   f:\tretw.n")
        .replace("beqz.n\ta10, e <board_init+0xe>", "beqz\ta10, f <board_init+0xf>")
        .replace(".text.board_init+0xe", ".text.board_init+0xf")
        .replace("mov.n\ta10, a2", "or\ta10, a2, a2")
    )
    assert function_diff.code(DISASSEMBLY) == function_diff.code(padded)


def test_an_instruction_or_a_call_counts():
    before = function_diff.code(DISASSEMBLY)
    assert function_diff.code(DISASSEMBLY.replace("mov.n\ta10, a2", "mov.n\ta10, a3")) != before
    assert function_diff.code(DISASSEMBLY.replace("callx8\ta8", "callx4\ta8")) != before
    assert function_diff.code(DISASSEMBLY.replace(".text.board_init+0xe", ".text.board_init+0x3")) != before


def test_data_by_bytes_and_relocations_without_debug_information():
    parsed = function_diff.parse(CONTENTS, RELOCATIONS)
    assert set(parsed) == {
        ("board.c.obj", ".rodata.board_init.str1.4"),
        ("board.c.obj", ".literal.board_init"),
    }
    assert "77696361" in parsed[("board.c.obj", ".rodata.board_init.str1.4")]
    shifted = function_diff.parse(CONTENTS, RELOCATIONS.replace("0x00000380", "0x0000037f"))
    assert shifted[("board.c.obj", ".literal.board_init")] != parsed[("board.c.obj", ".literal.board_init")]


HEADERS = """
In archive libmain.a:

auto_mode.c.obj:     file format elf32-xtensa-le

Sections:
Idx Name          Size      VMA       LMA       File off  Algn
  0 .text.logger_task 00000120  00000000  00000000  00000034  2**2
                  CONTENTS, ALLOC, LOAD, RELOC, READONLY, CODE
  1 .bss.s_watch_host 00000001  00000000  00000000  00000154  2**0
                  ALLOC
  2 .debug_info   00000010  00000000  00000000  00000154  2**0
                  CONTENTS, READONLY, DEBUGGING
"""


def test_variables_without_bytes_by_size():
    assert function_diff.sizes(HEADERS) == {("auto_mode.c.obj", ".bss.s_watch_host"): "size 1"}
    grown = function_diff.sizes(HEADERS.replace(".bss.s_watch_host 00000001", ".bss.s_watch_host 00000004"))
    assert grown != function_diff.sizes(HEADERS)


IRAM = """
In archive libmain.a:

can_node.c.obj:     file format elf32-xtensa-le


Disassembly of section .iram1.3:

00000000 <on_rx_done>:
   0:\tentry\ta1, 32
\t\t\t0: R_XTENSA_SLOT0_OP\t.iram1.3.literal
   3:\tretw.n
"""


def test_iram_functions_named_by_what_they_hold():
    names = function_diff.iram_names(IRAM)
    assert names == {("can_node.c.obj", "3"): "on_rx_done"}
    renumbered = IRAM.replace(".iram1.3", ".iram1.1")
    assert function_diff.code(IRAM, names) == function_diff.code(renumbered, function_diff.iram_names(renumbered))
    assert ("can_node.c.obj", ".iram1<on_rx_done>") in function_diff.code(IRAM, names)


def test_local_statics_without_their_file_order_number():
    assert function_diff.LOCAL_STATIC.sub(r"\g<name>$", ".bss.host$2 and .bss.l$1") == ".bss.host$ and .bss.l$"


def test_a_component_of_the_repository_left_out_is_named(tmp_path):
    repository = tmp_path / "dcipher"
    info = {
        "main": {"dir": str(repository / "firmware" / "main")},
        "medianav_key": {"dir": str(repository / "medianav" / "key")},
        "esp_wifi": {"dir": str(tmp_path / "esp-idf" / "components" / "esp_wifi")},
    }
    (tmp_path / "project_description.json").write_text(json.dumps({"build_component_info": info}))
    assert function_diff.unlisted(tmp_path, repository) == ["medianav_key"]


def test_a_build_with_an_unlisted_component_stops_the_comparison(tmp_path, monkeypatch):
    monkeypatch.setattr(function_diff, "unlisted", lambda build: ["medianav_key"])
    with pytest.raises(SystemExit, match="medianav_key"):
        function_diff.sections(tmp_path)


def test_a_listed_component_the_build_lacks_has_no_section(tmp_path):
    (tmp_path / "project_description.json").write_text(json.dumps({"build_component_info": {}}))
    assert function_diff.sections(tmp_path) == {}
