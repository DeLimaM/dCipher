"""medianav/vm/mali_dump.py: Mali-200 job snapshots, command lists, render states and shaders, on built snapshots."""

import importlib.util
import struct
from pathlib import Path

import pytest

MALI_DUMP = Path(__file__).resolve().parents[1] / "vm" / "mali_dump.py"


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


def build_job(vs_size=224, info_size=224, fs=None, first_length=None):
    """A GP job with one draw: VS list split by a continue, PLBU list with one render state and an end."""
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
    mem.words(RSW, *rsw)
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


def test_pp_snapshot_is_not_a_gp_job():
    snapshot = Memory().snapshot(core=md.CORE_PP, registers=[0, RSW] + [0] * 10)
    with pytest.raises(md.SnapshotError, match="not a GP job"):
        md.gp_job(snapshot)
    assert md.summary(snapshot)[1] == f"rsw 0x{RSW:08x}"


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
        (0x10000103, 0x40080000, "unknown"),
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
