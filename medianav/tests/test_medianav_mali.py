"""medianav/vm/mali_dump.py: Mali-200 job snapshots, command lists, render states and shaders, on built snapshots."""

import importlib.util
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

MALI_DUMP = Path(__file__).resolve().parents[1] / "vm" / "mali_dump.py"
VM = MALI_DUMP.parent


def _load():
    spec = importlib.util.spec_from_file_location("mali_dump", MALI_DUMP)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


md = _load()

VS_LIST = 0x41000000
VS_TAIL = 0x41001000  # second part of the VS list, reached by a continue
PLBU_LIST = 0x41002000
RSW = 0x41003000
VS_SHADER = 0x42000000
FS_SHADER = 0x42001000
ATTRIBUTES = 0x41004000
PTE_FLAGS = 0x7  # present, read, write


class Memory:
    """Mali virtual memory being filled, turned into a snapshot."""

    def __init__(self):
        self.pages = {}

    def put(self, va, data):
        for i, byte in enumerate(data):
            base = (va + i) & ~(md.PAGE - 1)
            page = self.pages.setdefault(base, bytearray(md.PAGE))
            page[(va + i) - base] = byte

    def words(self, va, *words):
        self.put(va, struct.pack(f"<{len(words)}I", *words))

    def snapshot(self, core=md.CORE_GP, registers=None):
        pages = {va: (va | PTE_FLAGS, bytes(page)) for va, page in self.pages.items()}
        return md.Snapshot(core, 0x3, 0x3FFC4000, registers or [0] * 38, pages)


def gp_registers(vs_end, plbu_end):
    registers = [0] * 38
    registers[0:4] = [VS_LIST, vs_end, PLBU_LIST, plbu_end]
    return registers


def fs_instruction(length, next_length, stop):
    """Control word then padding words: an instruction of `length` words."""
    ctrl = length | (0x20 if stop else 0) | (next_length << 19)
    return [ctrl] + [0xDEAD0000 + i for i in range(length - 1)]


def build_job(vs_size=224, info_size=224, fs=None, first_length=None, rsw_words=None, data=None):
    """A GP job with one draw: VS list split by a continue, PLBU list with one render state and an end.
    rsw_words: render state words to set, by index; data: more memory, words by address."""
    mem = Memory()
    mem.words(
        VS_LIST,
        VS_SHADER, 0x40000000 | (vs_size << 12),  # shader_address
        ((info_size >> 4) - 1) << 10, 0x10000040,  # shader_info
        VS_TAIL, 0xF0000000,  # continue
    )  # fmt: skip
    mem.words(
        VS_TAIL,
        0x01000100, 0x10000042,  # varying_attribute_count: 2 varyings, 2 attributes
        0x416C0180, 0x30070000,  # uniforms_address, 112 bytes
        ATTRIBUTES, 0x20000000 | (2 << 17),  # attributes_address, 2 streams
        0x04000001, 0x00000000,  # draw, 4 vertices
    )  # fmt: skip
    mem.words(ATTRIBUTES, 0x4007480C, 0xA405, 0x40074800, 0xA406)
    vs_end = VS_TAIL + 32
    mem.words(
        PLBU_LIST,
        RSW, 0x80000000,  # rsw_vertex_array
        0x00000000, 0x80000000,  # rsw_vertex_array with no RSW
        0x06000000, 0x00240000,  # draw_elements
        0x00000000, 0x50000000,  # end
    )  # fmt: skip
    plbu_end = PLBU_LIST + 64  # past the end command: the list stops on it
    fs = fs if fs is not None else fs_instruction(7, 0, stop=True)
    rsw = [0] * md.RSW_WORDS
    rsw[md.RSW_SHADER] = FS_SHADER | (fs[0] & 0x1F if first_length is None else first_length)
    for index, word in (rsw_words or {}).items():
        rsw[index] = word
    mem.words(RSW, *rsw)
    for va, words in (data or {}).items():
        mem.words(va, *words)
    mem.words(FS_SHADER, *fs)
    mem.put(VS_SHADER, bytes(range(256))[:vs_size])
    return mem.snapshot(registers=gp_registers(vs_end, plbu_end))


def test_snapshot_round_trip(tmp_path):
    snapshot = build_job()
    path = tmp_path / "job-0000-gp.bin"
    md.write(path, snapshot)
    loaded = md.load(path)
    assert (loaded.core, loaded.command, loaded.dte) == (md.CORE_GP, 0x3, 0x3FFC4000)
    assert loaded.registers == snapshot.registers
    assert loaded.pages == snapshot.pages


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"MALI", "too short"),
        (b"NOTAJOB!" + bytes(20), "not a Mali job snapshot"),
        (md.HEADER.pack(md.MAGIC, 0, 0, 0, 1, 1), "header says"),
    ],
)
def test_load_refuses_a_bad_file(tmp_path, data, message):
    path = tmp_path / "job.bin"
    path.write_bytes(data)
    with pytest.raises(md.SnapshotError, match=message):
        md.load(path)


def test_read_crosses_pages_and_refuses_unmapped_memory():
    mem = Memory()
    mem.put(0x1FFE, b"abcd")
    snapshot = mem.snapshot()
    assert snapshot.read(0x1FFE, 4) == b"abcd"
    with pytest.raises(md.SnapshotError, match="0x00003000 is not mapped"):
        snapshot.read(0x2FFE, 4)


def test_command_lists_follow_continues_and_stop_at_the_plbu_end():
    job = md.gp_job(build_job())
    assert [md.vs_name(c) for c in job.vs] == [
        "shader_address",
        "shader_info",
        "continue",
        "varying_attribute_count",
        "uniforms_address",
        "attributes_address",
        "draw",
    ]
    assert [md.plbu_name(c) for c in job.plbu] == ["rsw_vertex_array", "rsw_vertex_array", "draw_elements", "end"]


def test_command_list_that_never_reaches_its_end_is_refused():
    mem = Memory()
    mem.words(VS_LIST, VS_LIST, 0xF0000000)  # continue to itself
    snapshot = mem.snapshot(registers=gp_registers(VS_LIST + 8, PLBU_LIST))
    with pytest.raises(md.SnapshotError, match="does not reach"):
        md.gp_job(snapshot)


def test_shaders_of_a_gp_job():
    job = md.gp_job(build_job())
    vertex, fragment = job.shaders
    assert (vertex.kind, vertex.va, len(vertex.code), vertex.note) == ("vertex", VS_SHADER, 224, "")
    assert (fragment.kind, fragment.va, len(fragment.code), fragment.note) == ("fragment", FS_SHADER, 28, "stop")
    assert [va for va, _ in job.rsws] == [RSW]
    assert job.problems == []


def test_fragment_shader_spans_its_instructions_until_the_last():
    fs = fs_instruction(3, 5, stop=False) + fs_instruction(5, 0, stop=True)
    fragment = md.gp_job(build_job(fs=fs)).shaders[1]
    assert len(fragment.code) == 32
    assert fragment.note == "stop"


def test_fragment_shader_problems_are_reported():
    no_stop = md.gp_job(build_job(fs=fs_instruction(4, 0, stop=False))).shaders[1]
    assert no_stop.note == "no stop bit on the last instruction"
    job = md.gp_job(build_job(fs=fs_instruction(2, 0, stop=True), first_length=3))
    assert len(job.shaders) == 1
    assert any("says 2 words, 3 expected" in p for p in job.problems)
    zero = md.gp_job(build_job(fs=[0x20], first_length=0))
    assert any("zero-length instruction" in p for p in zero.problems)


def test_vertex_shader_size_disagreeing_with_shader_info_is_a_problem():
    job = md.gp_job(build_job(vs_size=224, info_size=240))
    assert job.shaders[0].note == "shader_info says 240 bytes"
    assert job.problems == ["vertex shader at 0x42000000: 224 bytes, shader_info says 240 bytes"]


def test_unmapped_render_state_and_shader_are_problems():
    snapshot = build_job()
    del snapshot.pages[RSW]
    del snapshot.pages[VS_SHADER]
    job = md.gp_job(snapshot)
    assert job.shaders == []
    assert job.problems == ["vertex shader: 0x42000000 is not mapped", "render state: 0x41003000 is not mapped"]


FRAME_LIST = 0x40020000
TARGET = 0x40200000
TARGET_PA = 0x30390000


def pp_registers(writebacks):
    """A PP register bank (0x10f0 bytes) with a render list, an RSW base and the given write-back units."""
    registers = [0] * (0x10F0 // 4)
    registers[0:2] = [FRAME_LIST, RSW]
    registers[0x44 // 4] = 0x3BF  # supersampled_height, 2 x 480 - 1
    for base, words in writebacks.items():
        registers[base // 4 : base // 4 + len(words)] = words
    return registers


def pp_snapshot(writebacks):
    mem = Memory()
    mem.words(FRAME_LIST, 0)
    snapshot = mem.snapshot(core=md.CORE_PP, registers=pp_registers(writebacks))
    snapshot.pages[TARGET] = (TARGET_PA | PTE_FLAGS, bytes(md.PAGE))
    return snapshot


def test_pp_snapshot_is_not_a_gp_job_and_the_reverse():
    snapshot = pp_snapshot({})
    with pytest.raises(md.SnapshotError, match="not a GP job"):
        md.gp_job(snapshot)
    with pytest.raises(md.SnapshotError, match="not a PP job"):
        md.pp_job(build_job())


BLOCK_A = 0x40030000
BLOCK_B = 0x40030080


def call(va):
    """Low word of a render list call of the polygon list at va, as libMali writes it."""
    return 0xE0000002 | va >> 3


def tiled_snapshot(render_list, blocks):
    """PP snapshot whose render list (pairs of words) calls polygon lists (block address -> pairs of words)."""
    mem = Memory()
    mem.words(FRAME_LIST, *render_list)
    for va, words in blocks.items():
        mem.words(va, *words)
    return mem.snapshot(core=md.CORE_PP, registers=pp_registers({}))


STATE = md.PLB_CMD_STATE | 0x416C00C0 >> 4


def test_tiles_reach_the_triangles_of_their_block_lists():
    snapshot = tiled_snapshot(
        [0, 0xB8000000, call(BLOCK_A), 0xB0000000, 0, 0xB8000101, call(BLOCK_A), 0xB0000000, 0, 0xB8000002,
         call(BLOCK_B), 0xB0000000, 0, md.PP_CMD_END],
        {
            BLOCK_A: [0x416C0140, STATE, 0x00010000, md.PLB_CMD_TRIANGLE | 2, 0x00030001, md.PLB_CMD_TRIANGLE | 2,
                      0, md.PLB_CMD_END],
            BLOCK_B: [0, md.PLB_CMD_END],
        },
    )  # fmt: skip
    first = md.Triangle(0x416C0140, 0x416C00C0, (0, 1, 2))
    second = md.Triangle(0x416C0140, 0x416C00C0, (1, 3, 2))
    assert md.call_target(call(BLOCK_B)) == BLOCK_B
    assert md.tile_lists(snapshot) == {(0, 0): [first, second], (1, 1): [first, second], (2, 0): []}


@pytest.mark.parametrize(
    ("render_list", "block", "message"),
    [
        ([0, 0xB8000000, call(BLOCK_A), 0xB0000000, 0, md.PP_CMD_END], [0, 0x77000000], "polygon list: command"),
        ([0, 0xB8000000, call(BLOCK_A), 0xB0000000, 0, md.PP_CMD_END], [1, md.PLB_CMD_TRIANGLE], "polygon list"),
        ([0, 0xB8000000, call(BLOCK_A), 0xB0000000, 0, md.PP_CMD_END], [0x416C0140, STATE] * 16, "no end within 16"),
        ([call(BLOCK_A), 0xB0000000, 0, md.PP_CMD_END], [0, md.PLB_CMD_END], "render list: command"),
        ([0, 0xB8000000, 0, 0x12345678, 0, md.PP_CMD_END], [0, md.PLB_CMD_END], "render list: command 0x12345678"),
    ],
)
def test_tile_lists_refuse_what_the_model_does_not_write(render_list, block, message):
    """An unknown command, a triangle before any draw state, a list without end, a call before a tile, an
    unknown render list command."""
    with pytest.raises(md.SnapshotError, match=message):
        md.tile_lists(tiled_snapshot(render_list, {BLOCK_A: block}))


def test_render_list_without_end_is_refused(monkeypatch):
    monkeypatch.setattr(md, "MAX_COMMANDS", 4)
    with pytest.raises(md.SnapshotError, match="render list: no end"):
        md.tile_lists(tiled_snapshot([0, 0xB8000000] * 4, {}))


def test_cli_tiles(tmp_path, capsys):
    path = tmp_path / "job-0001-pp.bin"
    md.write(
        path,
        tiled_snapshot(
            [0, 0xB8000100, call(BLOCK_A), 0xB0000000, 0, 0xB8000000, call(BLOCK_A), 0xB0000000, 0, md.PP_CMD_END],
            {BLOCK_A: [0x416C0140, STATE, 0x00010000, md.PLB_CMD_TRIANGLE | 2, 0, md.PLB_CMD_END]},
        ),
    )
    assert md.main(["tiles", str(path)]) == 0
    assert capsys.readouterr().out.splitlines() == ["tile 0 0: 416c00c0:0,1,2", "tile 0 1: 416c00c0:0,1,2"]


def test_pp_job_frame_registers_and_colour_write_back():
    """Write-back 0 to an RGB565 target 800 pixels wide (pitch 200 x 8 bytes), units 1 and 2 off."""
    job = md.pp_job(pp_snapshot({0x100: [2, TARGET + 0x40, 0, 0, 0, 200, 0]}))
    assert job.frame["render_list"] == FRAME_LIST
    assert job.frame["rsw_base"] == RSW
    assert job.frame["supersampled_height"] == 0x3BF
    assert len(job.frame) == len(md.PP_FRAME)
    assert job.writebacks == [md.WriteBack(0, 2, TARGET + 0x40, TARGET_PA + 0x40, 0, 0, 1600, 0)]
    assert job.problems == []


def test_pp_job_unmapped_target_is_a_problem():
    job = md.pp_job(pp_snapshot({0x200: [1, 0x50000000, 0, 0, 0, 100, 0]}))
    assert job.writebacks[0].unit == 1
    assert job.writebacks[0].pa is None
    assert job.problems == ["write-back 1: target 0x50000000 is not mapped"]


def test_pp_summary_names_registers_and_write_backs():
    lines = md.summary(pp_snapshot({0x100: [2, TARGET, 0, 0, 0, 200, 0], 0x300: [9, 0x50000000, 7, 0, 2, 4, 1]}))
    assert lines[1] == f"render_list 0x{FRAME_LIST:08x}"
    assert f"rsw_base 0x{RSW:08x}" in lines
    assert not any(line.startswith("unused") for line in lines)
    assert (
        f"write-back 0: colour at 0x{TARGET:08x} (0x{TARGET_PA:08x}), format B5G6R5, layout 0, pitch 1600 bytes,"
        " flags 0x0"
    ) in lines
    assert "write-back 2: type 9 at 0x50000000 (unmapped), format 0x7, layout 2, pitch 32 bytes, flags 0x1" in lines
    assert lines[-1] == "problem: write-back 2: target 0x50000000 is not mapped"


def test_mbs1_wraps_the_code_as_lima_disasm_reads_it():
    code = bytes(range(28))
    data = md.mbs1(md.Shader("fragment", FS_SHADER, code))
    assert data[:4] == b"MBS1" and struct.unpack_from("<I", data, 4)[0] == len(data) - 8
    assert data[8:12] == b"CFRA"
    assert data[20:24] == b"DBIN" and struct.unpack_from("<I", data, 24)[0] == len(code)
    assert data[28:] == code
    assert md.mbs1(md.Shader("vertex", VS_SHADER, code))[8:12] == b"CVER"


@pytest.mark.parametrize(
    ("second", "first", "name"),
    [
        (0x00000000, 0, "empty"),
        (0x10000041, 3, "unknown1"),
        (0x20000000, 0x416C0200, "attributes_address"),
        (0x20000008, 0x416C0300, "varyings_address"),
        (0x30070000, 0x416C0180, "uniforms_address"),
        (0x50000000, 0x00018000, "semaphore"),
        (0x60000000, 0, "unknown2"),
        (0x70000000, 0x40000040, "unknown"),
    ],
)
def test_vs_command_names(second, first, name):
    assert md.vs_name(md.Command(0, first, second)) == name


@pytest.mark.parametrize(
    ("second", "first", "name"),
    [
        (0x00000000, 0, "empty"),
        (0x00000000, 0x06000000, "draw_arrays"),
        (0x10000109, 0x31001D00, "tiled_dimensions"),
        (0x10000103, 0x40080000, "alloc_start"),
        (0x10000104, 0x400D0000, "alloc_end"),
        (0x20000000, 0x4002C580, "block_table"),
        (0x28000000, 0x4002C580, "array_address"),
        (0x30000000, 0x0D, "block_stride"),
        (0x60000000, 0x00010001, "semaphore"),
        (0x70000000, 0, "scissors"),
        (0xF0000000, PLBU_LIST, "continue"),
        (0xA0000103, 0x400041C0, "unknown"),
    ],
)
def test_plbu_command_names(second, first, name):
    assert md.plbu_name(md.Command(0, first, second)) == name


def test_cli_summary_and_extract(tmp_path, capsys):
    path = tmp_path / "job-0000-gp.bin"
    md.write(path, build_job())
    assert md.main(["summary", str(path)]) == 0
    out = capsys.readouterr().out
    assert "VS list, 7 commands:" in out
    assert "draw: shader 0x42000000, 4 vertices, 2 attributes, 2 varyings, 112 bytes of uniforms" in out
    assert "[1] 0x40074800 stride 20 type 0x101 x3" in out
    assert "fragment shader 0x42001000, 28 bytes (stop)" in out
    assert md.main(["extract", str(path), str(tmp_path / "out")]) == 0
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["fragment-42001000.mbs", "vertex-42000000.mbs"]
    bad = tmp_path / "bad.bin"
    bad.write_bytes(b"x")
    assert md.main(["summary", str(bad)]) == 1
    assert "too short" in capsys.readouterr().err


@pytest.mark.parametrize("info_first", [False, True])
def test_shader_info_is_checked_before_or_after_the_address_and_without_a_draw(info_first):
    mem = Memory()
    address = (VS_SHADER, 0x40000000 | (224 << 12))
    info = (((240 >> 4) - 1) << 10, 0x10000040)
    mem.words(VS_LIST, *(info + address if info_first else address + info))
    mem.put(VS_SHADER, bytes(224))
    job = md.gp_job(mem.snapshot(registers=gp_registers(VS_LIST + 16, PLBU_LIST)))
    assert job.problems == ["vertex shader at 0x42000000: 224 bytes, shader_info says 240 bytes"]
    assert len(job.shaders) == 1


def test_shaders_shared_by_several_draws_are_listed_once():
    mem = Memory()
    mem.words(
        VS_LIST,
        VS_SHADER, 0x40000000 | (32 << 12), 0x04000001, 0,  # shader_address, draw
        VS_SHADER, 0x40000000 | (32 << 12), 0x04000001, 0,
    )  # fmt: skip
    mem.words(PLBU_LIST, RSW, 0x80000000, RSW + 0x40, 0x80000000, 0, 0x50000000)
    for rsw in (RSW, RSW + 0x40):
        mem.words(rsw + md.RSW_SHADER * 4, FS_SHADER | 1)
    mem.words(FS_SHADER, 1 | 0x20)
    mem.put(VS_SHADER, bytes(32))
    job = md.gp_job(mem.snapshot(registers=gp_registers(VS_LIST + 32, PLBU_LIST + 24)))
    assert [(s.kind, s.va) for s in job.shaders] == [("vertex", VS_SHADER), ("fragment", FS_SHADER)]
    assert len(job.rsws) == 2


def test_draws_carry_their_counts_uniforms_and_attribute_streams():
    (draw,) = md.gp_job(build_job()).draws
    assert (draw.shader, draw.vertices, draw.varyings, draw.attributes, draw.uniform_bytes) == (VS_SHADER, 4, 2, 2, 112)
    assert draw.streams == [md.Stream(0x4007480C, 20, 0x101, 2), md.Stream(0x40074800, 20, 0x101, 3)]


def test_unmapped_attribute_streams_are_a_problem():
    snapshot = build_job()
    del snapshot.pages[ATTRIBUTES]
    job = md.gp_job(snapshot)
    assert job.draws[0].streams == []
    assert job.problems == ["attributes: 0x41004000 is not mapped"]


FS_UNIFORM_TABLE = 0x41005000
FS_UNIFORMS = 0x41005040
TEX_TABLE = 0x41005080
TEX_DESC = 0x41007000  # a page of its own, removed by a test
TEXELS = 0x41006000


def textured_job(size_code=1, samplers=1):
    """A render state with fragment uniforms (16 bytes for size code 1) and one RGBA8888 texture in 16 x 16 blocks,
    its texel address spread over descriptor words 6 and 7."""
    texel_words = (TEXELS >> 6) << 30
    return build_job(
        rsw_words={
            md.RSW_UNIFORMS: FS_UNIFORM_TABLE | size_code,
            md.RSW_TEXTURES: TEX_TABLE,
            md.RSW_AUX0: (samplers << 14) | 0xA1,
        },
        data={
            FS_UNIFORM_TABLE: [FS_UNIFORMS, 0],
            FS_UNIFORMS: [0x3B333266, 0x3C003666, 0x11112222, 0x33334444],
            TEX_TABLE: [TEX_DESC],
            TEX_DESC: [0x96, 0x400, 0x813800, 0x10010, 0, 0, (texel_words & 0xFFFFFFFF) | 0x6000, texel_words >> 32],
            TEXELS: [0xFF0000FF, 0xFF00FF00, 0xFFFFFFFF, 0xFFFF0000],
        },
    )


def test_render_state_gives_its_fragment_uniforms_and_textures():
    job = md.gp_job(textured_job())
    assert job.uniforms == {RSW: struct.pack("<4I", 0x3B333266, 0x3C003666, 0x11112222, 0x33334444)}
    assert job.textures == {RSW: [md.Texture(TEX_DESC, 0x16, 3, TEXELS)]}
    assert job.problems == []
    lines = md.summary(textured_job(size_code=0))
    assert "  fragment uniforms (16-bit words): 3266 3b33 3666 3c00" in lines
    assert f"  texture at 0x{TEX_DESC:08x}: RGBA8888, 16x16 blocks, texels at 0x{TEXELS:08x}" in lines


def test_render_state_without_uniforms_or_samplers():
    job = md.gp_job(build_job())
    assert job.uniforms == {}
    assert job.textures == {RSW: []}
    assert md.gp_job(textured_job(samplers=0)).textures == {RSW: []}


def test_unmapped_texture_descriptor_is_a_problem():
    snapshot = textured_job()
    del snapshot.pages[TEX_DESC & ~(md.PAGE - 1)]
    job = md.gp_job(snapshot)
    assert job.textures == {}
    assert job.problems == [f"render state 0x{RSW:08x}: 0x{TEX_DESC:08x} is not mapped"]


@pytest.mark.skipif(not shutil.which("clang-20"), reason="clang-20 missing")
def test_pp_job_writes_the_clear_colour_tile_by_tile(tmp_path):
    # mali_pp.c built for the host with AddressSanitizer: a write past a target or the list aborts the program.
    # Tile map: P holds the clear colour, . is untouched, ? is partly written.
    program = tmp_path / "mali_pp_test"
    sources = [Path(__file__).parent / "medianav_host" / "mali_pp_test.c", VM / "mali_pp.c"]
    flags = ["-fsanitize=address", "-g", "-Wall", "-Wextra", "-Werror", f"-I{VM}"]
    subprocess.run(["clang-20", *flags, *map(str, sources), "-o", str(program)], check=True)
    result = subprocess.run([str(program)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines() == [
        "rgb565 cb26 1993 0000 ffff",
        "five tiles",
        "  tiles 5 calls 5 ended 1",
        "  target PPP/PP. spare intact",
        "unknown command",
        "  log render list: unknown command 0x12345678 0x00005678 at 0x40000010",
        "  tiles 0 calls 1 ended 0",
        "  target .../... spare intact",
        "render list not mapped",
        "  log render list: 0x60000000 not mapped",
        "  tiles 0 calls 0 ended 0",
        "  target .../... spare intact",
        "other units",
        "  log write-back 1: type 2 format 3 layout 0 not written",
        "  log write-back 2: type 1 format 0 layout 0 not written",
        "  tiles 1 calls 1 ended 1",
        "  target .../..P spare intact",
        "target not mapped",
        "  log write-back 0: target 0x40200ba0 not mapped, tile (0, 1) left out",
        "  tiles 1 calls 2 ended 1",
        "  target P../?.. spare intact",
        "target elsewhere",
        "  log write-back 0: target 0x60000000 not mapped, tile (0, 0) left out",
        "  tiles 0 calls 1 ended 1",
        "  target .../... spare intact",
        "no end",
        "  log render list: no end within 131072 commands",
        "  tiles 0 calls 131072 ended 0",
        "  target .../... spare intact",
    ]


@pytest.mark.skipif(not shutil.which("clang-20"), reason="clang-20 missing")
def test_gp_vertex_shader_runs_the_vs_list(tmp_path):
    # mali_gp.c built for the host with AddressSanitizer, on shaders written field by field. Each shader case prints
    # its first three varyings, or what the model logged when it refused one; each list case its stats and the output
    # words (- is untouched): positions (4 floats, stride 16) then the second varying (2 floats, stride 12).
    program = tmp_path / "mali_gp_test"
    sources = [Path(__file__).parent / "medianav_host" / "mali_gp_test.c", VM / "mali_gp.c"]
    flags = ["-fsanitize=address", "-g", "-Wall", "-Wextra", "-Werror", f"-I{VM}"]
    subprocess.run(["clang-20", *flags, *map(str, sources), "-lm", "-o", str(program)], check=True)
    result = subprocess.run([str(program)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines() == [
        "units",
        "  v0 8 -17 -2.5 4 v1 0 0 0 0 v2 0 0 0 0",
        "history",
        "  v0 2 3 5 4 v1 2 3 5 4 v2 5 13 4 0",
        "registers",
        "  v0 17 13 7 11 v1 0 0 0 0 v2 0 0 0 0",
        "reciprocal",
        "  v0 0.25 0.1 0 0 v1 0 0 0 0 v2 0 0 0 0",
        "acc floor",
        "  log vertex shader: instruction 0, acc operation not run",
        "mul select",
        "  log vertex shader: instruction 0, mul operation not run",
        "pass preexp2",
        "  log vertex shader: instruction 0, pass operation not run",
        "complex exp2",
        "  log vertex shader: instruction 0, complex operation not run",
        "branch",
        "  log vertex shader: instruction 0, branch not run",
        "temporary store",
        "  log vertex shader: instruction 0, temporary store not run",
        "store of the unknown unit",
        "  log vertex shader: instruction 0 stores the unknown unit",
        "unknown source",
        "  log vertex shader: instruction 0 reads unknown source 8",
        "load offset",
        "  log vertex shader: instruction 0, load offset not run",
        "uniform past the count",
        "  log vertex shader: instruction 0 loads uniform 2 of 2",
        "attribute past the count",
        "  log vertex shader: instruction 0 reads attribute 2 of 2",
        "no log callback",
        "  run 0",
        "complex2 stored",
        "  log vertex shader: instruction 0, complex2 result read other than by complex1",
        "complex2 read by an acc",
        "  log vertex shader: instruction 0, complex2 result read other than by complex1",
        "complex2 read two instructions later",
        "  log vertex shader: instruction 0, complex2 result read other than by complex1",
        "two draws",
        "  commands 13 draws 2 vertices 6 skipped 0 ended 1",
        "  position 0 10 0 1 1 11 0 1 2 12 0 1 - - - - -",
        "  varying -0.5 0 - -1.5 1.5 - -2.5 3 - -",
        "draw before its setup",
        "  log vs list: draw before its shader, counts or descriptors",
        "  commands 1 draws 0 vertices 0 skipped 1 ended 1",
        "  position - - - - - - - - - - - - - - - - -",
        "  varying - - - - - - - - - -",
        "unknown command",
        "  log vs list: unknown command 0x20040008 0x40103000 at 0x40000000",
        "  commands 1 draws 0 vertices 0 skipped 0 ended 0",
        "  position - - - - - - - - - - - - - - - - -",
        "  varying - - - - - - - - - -",
        "list not mapped",
        "  log vs list: 0x60000000 not mapped",
        "  commands 0 draws 0 vertices 0 skipped 0 ended 0",
        "  position - - - - - - - - - - - - - - - - -",
        "  varying - - - - - - - - - -",
        "no end",
        "  log vs list: no end within 65536 commands",
        "  commands 65536 draws 0 vertices 0 skipped 0 ended 0",
        "  position - - - - - - - - - - - - - - - - -",
        "  varying - - - - - - - - - -",
        "attribute of an unread type",
        "  log vs list: attribute 1 of type 0x003 not read",
        "  log vs list: attribute 1 of type 0x003 not read",
        "  commands 13 draws 0 vertices 0 skipped 2 ended 1",
        "  position - - - - - - - - - - - - - - - - -",
        "  varying - - - - - - - - - -",
        "varying of an unwritten type",
        "  log vs list: varying 1 of type 0x003 not written",
        "  log vs list: varying 1 of type 0x003 not written",
        "  commands 13 draws 0 vertices 0 skipped 2 ended 1",
        "  position - - - - - - - - - - - - - - - - -",
        "  varying - - - - - - - - - -",
        "too many attributes",
        "  log vs list: 17 attributes and 2 varyings, 32 descriptors",
        "  log vs list: 17 attributes and 2 varyings, 32 descriptors",
        "  commands 13 draws 0 vertices 0 skipped 2 ended 1",
        "  position - - - - - - - - - - - - - - - - -",
        "  varying - - - - - - - - - -",
        "too few descriptors",
        "  log vs list: 2 attributes and 2 varyings, 16 descriptors",
        "  log vs list: 2 attributes and 2 varyings, 16 descriptors",
        "  commands 13 draws 0 vertices 0 skipped 2 ended 1",
        "  position - - - - - - - - - - - - - - - - -",
        "  varying - - - - - - - - - -",
        "descriptor not mapped",
        "  log vs list: descriptor 0 at 0x60000000 not mapped",
        "  log vs list: descriptor 0 at 0x60000000 not mapped",
        "  commands 13 draws 0 vertices 0 skipped 2 ended 1",
        "  position - - - - - - - - - - - - - - - - -",
        "  varying - - - - - - - - - -",
        "attribute not mapped",
        "  log vs list: attribute 1 at 0x40106100 not mapped",
        "  log vs list: attribute 1 at 0x40106100 not mapped",
        "  commands 13 draws 0 vertices 2 skipped 2 ended 1",
        "  position 0 10 0 1 - - - - - - - - - - - - -",
        "  varying -0.5 0 - - - - - - - -",
        "varying not mapped",
        "  log vs list: varying 1 at 0x40106100 not mapped",
        "  log vs list: varying 1 at 0x40106100 not mapped",
        "  commands 13 draws 0 vertices 2 skipped 2 ended 1",
        "  position 0 10 0 1 1 11 0 1 - - - - - - - - -",
        "  varying -0.5 0 - - - - - - - -",
        "shader not mapped",
        "  log vs list: shader at 0x60000000 not mapped",
        "  log vs list: shader at 0x60000000 not mapped",
        "  commands 13 draws 0 vertices 0 skipped 2 ended 1",
        "  position - - - - - - - - - - - - - - - - -",
        "  varying - - - - - - - - - -",
        "shader of no instruction",
        "  log vs list: shader of 0 bytes",
        "  log vs list: shader of 0 bytes",
        "  commands 13 draws 0 vertices 0 skipped 2 ended 1",
        "  position - - - - - - - - - - - - - - - - -",
        "  varying - - - - - - - - - -",
        "uniforms not mapped",
        "  log vs list: uniforms at 0x60000000 not mapped",
        "  log vs list: uniforms at 0x60000000 not mapped",
        "  commands 13 draws 0 vertices 0 skipped 2 ended 1",
        "  position - - - - - - - - - - - - - - - - -",
        "  varying - - - - - - - - - -",
        "shader that the model refuses",
        "  log vertex shader: instruction 0 reads unknown source 8",
        "  log vertex shader: instruction 0 reads unknown source 8",
        "  commands 13 draws 0 vertices 0 skipped 2 ended 1",
        "  position - - - - - - - - - - - - - - - - -",
        "  varying - - - - - - - - - -",
    ]


@pytest.mark.skipif(not shutil.which("clang-20"), reason="clang-20 missing")
def test_plbu_bins_each_triangle_into_the_blocks_under_it(tmp_path):
    # mali_plbu.c built for the host with AddressSanitizer, on lists written word by word. Each case prints the lines
    # the model logged, its stats and each block's polygon list: s (render state/positions), t (vertex numbers),
    # e (end), - for a block never written. Frame of 8 x 4 tiles in blocks of 2 x 2 tiles.
    program = tmp_path / "mali_plbu_test"
    sources = [Path(__file__).parent / "medianav_host" / "mali_plbu_test.c", VM / "mali_plbu.c"]
    flags = ["-fsanitize=address", "-g", "-Wall", "-Wextra", "-Werror", f"-I{VM}"]
    subprocess.run(["clang-20", *flags, *map(str, sources), "-lm", "-o", str(program)], check=True)
    result = subprocess.run([str(program)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines() == [
        "three draws",
        "  commands 37 draws 3 triangles 4 outside 0 refs 18 lost 0 skipped 0 ended 1",
        "  block 0: s40200040/40102000 t0,1,2 s40200040/40102100 t0,1,2 t2,1,3 e",
        "  block 1: s40200040/40102100 t0,1,2 t2,1,3 e",
        "  block 2: s40200040/40102100 t0,1,2 t2,1,3 e",
        "  block 3: s40200040/40102100 t0,1,2 t2,1,3 e",
        "  block 4: s40200040/40102100 t0,1,2 t2,1,3 e",
        "  block 5: s40200040/40102100 t0,1,2 t2,1,3 e",
        "  block 6: s40200040/40102100 t0,1,2 t2,1,3 e",
        "  block 7: s40200040/40102100 t0,1,2 t2,1,3 s40200040/40103000 t0,1,2 e",
        "list that ends at its end register and follows a continue",
        "  commands 17 draws 1 triangles 1 outside 0 refs 8 lost 0 skipped 0 ended 1",
        "  block 0: s40200040/40102000 t0,1,2 e",
        "  block 1: s40200040/40102000 t0,1,2 e",
        "  block 2: s40200040/40102000 t0,1,2 e",
        "  block 3: s40200040/40102000 t0,1,2 e",
        "  block 4: s40200040/40102000 t0,1,2 e",
        "  block 5: s40200040/40102000 t0,1,2 e",
        "  block 6: s40200040/40102000 t0,1,2 e",
        "  block 7: s40200040/40102000 t0,1,2 e",
        "viewport clips",
        "  commands 21 draws 1 triangles 1 outside 0 refs 6 lost 0 skipped 0 ended 1",
        "  block 0: s40200040/40102000 t0,1,2 e",
        "  block 1: s40200040/40102000 t0,1,2 e",
        "  block 2: s40200040/40102000 t0,1,2 e",
        "  block 3: e",
        "  block 4: s40200040/40102000 t0,1,2 e",
        "  block 5: s40200040/40102000 t0,1,2 e",
        "  block 6: s40200040/40102000 t0,1,2 e",
        "  block 7: e",
        "triangles outside and not finite",
        "  commands 21 draws 1 triangles 4 outside 4 refs 0 lost 0 skipped 0 ended 1",
        "  block 0: e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "triangle on the right and bottom edges of the frame",
        "  commands 21 draws 1 triangles 1 outside 0 refs 1 lost 0 skipped 0 ended 1",
        "  block 0: e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: s40200040/40102000 t0,1,2 e",
        "lines of 256 vertices, first word zero",
        "  log plbu list: draw of mode 1 not run",
        "  commands 21 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 1 ended 1",
        "  block 0: e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "full block",
        "  log plbu list: draw 1, 6 triangle references left out of full blocks",
        "  commands 21 draws 1 triangles 20 outside 0 refs 14 lost 6 skipped 0 ended 1",
        "  block 0: s40200040/40102000 t0,1,2 t3,4,5 t6,7,8 t9,10,11 t12,13,14 t15,16,17 t18,19,20 t21,22,23"
        " t24,25,26 t27,28,29 t30,31,32 t33,34,35 t36,37,38 t39,40,41 e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "blocks start empty at each block table",
        "  commands 22 draws 1 triangles 1 outside 0 refs 8 lost 0 skipped 0 ended 1",
        "  block 0: e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "scissors",
        "  log plbu list: unknown command 0x70000000 0x00000000 at 0x40000058",
        "  commands 12 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 0 ended 0",
        "  block 0: e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "unknown register",
        "  log plbu list: unknown command 0x10000102 0x00000000 at 0x40000058",
        "  commands 12 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 0 ended 0",
        "  block 0: e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "block step too large",
        "  log plbu list: block step 0x00000009 not run",
        "  commands 1 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 0 ended 0",
        "  block 0: -",
        "  block 1: -",
        "  block 2: -",
        "  block 3: -",
        "  block 4: -",
        "  block 5: -",
        "  block 6: -",
        "  block 7: -",
        "block step too large down",
        "  log plbu list: block step 0x00090000 not run",
        "  commands 1 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 0 ended 0",
        "  block 0: -",
        "  block 1: -",
        "  block 2: -",
        "  block 3: -",
        "  block 4: -",
        "  block 5: -",
        "  block 6: -",
        "  block 7: -",
        "list not mapped",
        "  log plbu list: 0x60000000 not mapped",
        "  commands 0 ended 0",
        "no end",
        "  log plbu list: no end within 65536 commands",
        "  commands 65536 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 0 ended 0",
        "  block 0: -",
        "  block 1: -",
        "  block 2: -",
        "  block 3: -",
        "  block 4: -",
        "  block 5: -",
        "  block 6: -",
        "  block 7: -",
        "block table before the block step",
        "  log plbu list: block table before the block step, tiled dimensions or block stride",
        "  commands 1 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 0 ended 0",
        "  block 0: -",
        "  block 1: -",
        "  block 2: -",
        "  block 3: -",
        "  block 4: -",
        "  block 5: -",
        "  block 6: -",
        "  block 7: -",
        "block table before the tiled dimensions",
        "  log plbu list: block table before the block step, tiled dimensions or block stride",
        "  commands 2 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 0 ended 0",
        "  block 0: -",
        "  block 1: -",
        "  block 2: -",
        "  block 3: -",
        "  block 4: -",
        "  block 5: -",
        "  block 6: -",
        "  block 7: -",
        "block table before the block stride",
        "  log plbu list: block table before the block step, tiled dimensions or block stride",
        "  commands 3 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 0 ended 0",
        "  block 0: -",
        "  block 1: -",
        "  block 2: -",
        "  block 3: -",
        "  block 4: -",
        "  block 5: -",
        "  block 6: -",
        "  block 7: -",
        "block stride disagreeing with the step",
        "  log plbu list: block stride 3 for 4 blocks across",
        "  commands 4 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 0 ended 0",
        "  block 0: -",
        "  block 1: -",
        "  block 2: -",
        "  block 3: -",
        "  block 4: -",
        "  block 5: -",
        "  block 6: -",
        "  block 7: -",
        "block table not mapped",
        "  log plbu list: block table at 0x60000000 not mapped",
        "  commands 4 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 0 ended 0",
        "  block 0: -",
        "  block 1: -",
        "  block 2: -",
        "  block 3: -",
        "  block 4: -",
        "  block 5: -",
        "  block 6: -",
        "  block 7: -",
        "block not mapped",
        "  log plbu list: block 5 at 0x60000000 not mapped",
        "  commands 5 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 0 ended 0",
        "  block 0: e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: -",
        "  block 6: -",
        "  block 7: -",
        "block not mapped for a triangle",
        "  log plbu list: block 2 at 0x40210000 not mapped",
        "  commands 21 draws 0 triangles 1 outside 0 refs 2 lost 0 skipped 1 ended 1",
        "  block 0: s40200040/40102000 t0,1,2 e",
        "  block 1: s40200040/40102000 t0,1,2 e",
        "  block 2: -",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "block not mapped for a triangle after its state",
        "  log plbu list: block 2 at 0x40210000 not mapped",
        "  commands 21 draws 0 triangles 1 outside 0 refs 2 lost 0 skipped 1 ended 1",
        "  block 0: s40200040/40102000 t0,1,2 e",
        "  block 1: s40200040/40102000 t0,1,2 e",
        "  block 2: -",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "draw before its block table",
        "  log plbu list: draw before its block table, render state or viewport",
        "  commands 10 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 1 ended 1",
        "  block 0: -",
        "  block 1: -",
        "  block 2: -",
        "  block 3: -",
        "  block 4: -",
        "  block 5: -",
        "  block 6: -",
        "  block 7: -",
        "draw before its whole viewport",
        "  log plbu list: draw before its block table, render state or viewport",
        "  commands 16 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 1 ended 1",
        "  block 0: e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "draw before its render state",
        "  log plbu list: draw before its block table, render state or viewport",
        "  commands 17 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 1 ended 1",
        "  block 0: e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "lines",
        "  log plbu list: draw of mode 1 not run",
        "  commands 22 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 1 ended 1",
        "  block 0: e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "culling",
        "  log plbu list: culling (primitive setup 0x00022000) not run",
        "  commands 22 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 1 ended 1",
        "  block 0: e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "8-bit indices",
        "  log plbu list: index size 1 not read",
        "  commands 24 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 1 ended 1",
        "  block 0: e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "indexed draw before its indices",
        "  log plbu list: indexed draw before its destination or indices",
        "  commands 23 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 1 ended 1",
        "  block 0: e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "indexed draw before its destination",
        "  log plbu list: indexed draw before its destination or indices",
        "  commands 23 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 1 ended 1",
        "  block 0: e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "draw_arrays from vertex 3",
        "  log plbu list: draw_arrays from vertex 3 not run",
        "  commands 22 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 1 ended 1",
        "  block 0: e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "positions not on 16 bytes",
        "  log plbu list: positions at 0x40103008 not on 16 bytes",
        "  commands 24 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 1 ended 1",
        "  block 0: e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "position not mapped",
        "  log plbu list: position at 0x40210000 not mapped",
        "  commands 22 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 1 ended 1",
        "  block 0: e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "index not mapped",
        "  log plbu list: index at 0x60000000 not mapped",
        "  commands 24 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 1 ended 1",
        "  block 0: e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "index below the start",
        "  log plbu list: index 0 below the draw's start 5",
        "  commands 24 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 1 ended 1",
        "  block 0: e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "draw_arrays past the vertex limit",
        "  log plbu list: draw of more than 65536 vertices not run",
        "  commands 21 draws 0 triangles 65534 outside 65534 refs 0 lost 0 skipped 1 ended 1",
        "  block 0: e",
        "  block 1: e",
        "  block 2: e",
        "  block 3: e",
        "  block 4: e",
        "  block 5: e",
        "  block 6: e",
        "  block 7: e",
        "no log callback",
        "  commands 1 draws 0 triangles 0 outside 0 refs 0 lost 0 skipped 0 ended 0",
        "  block 0: -",
        "  block 1: -",
        "  block 2: -",
        "  block 3: -",
        "  block 4: -",
        "  block 5: -",
        "  block 6: -",
        "  block 7: -",
    ]
