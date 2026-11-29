"""Mali-200 job snapshots of the `medianav` machine (mali=on,mali-dump=DIR): command lists, state and shaders.

A snapshot is written at each GP or PP job start. All words are little-endian: magic "MALIJOB1", core (0 GP, 1 PP),
value written to the command register, MMU page directory address, number of register words R, number of pages P;
then the R words of the core's register bank; then P records of Mali virtual address, page table entry and 4096
bytes of content, one per page that the MMU maps present.

The GP job runs two command lists, each a series of two-word commands: the vertex shader list (VS) from GP registers
0x00 to 0x04, the polygon list builder list (PLBU) from 0x08 to 0x0c. A command with 0xf in the top nibble of its
second word continues at the address in its first word. The VS list gives the vertex shader (address and size); the
PLBU list gives the render state (RSW, 16 words), whose word 9 holds the fragment shader address with the length of
its first instruction in the low 5 bits, word 11 the fragment uniforms (address of a table whose first word points to
them, size code in the low 4 bits) and word 12 the table of texture descriptor addresses, one per sampler (count in
bits 14 and up of word 13). A texture descriptor gives the texel format (word 0, bits 0-5), the layout (word 6, bits
13-14: 0 linear, 3 in 16 x 16 blocks) and the texel address (26 bits from bit 30 of word 6, in 64-byte units).
A fragment shader instruction starts with a control word: length in words
(bits 0-4), stop (bit 5), length of the next instruction (bits 19-24, 0 after the last). Vertex shader instructions
are 16 bytes. Command encodings: Mesa's Lima driver (lima_gpu.h, lima_parser.c, ir/pp/codegen.h); render state
and texture fields: lima_draw.c, lima_texture.h.

The PP job is described by its frame registers (0x00 to 0x58, Lima's lima_pp_frame_reg: render list, RSW base,
clear values, fragment stack...) and three write-back units at 0x100, 0x200 and 0x300 (lima_pp_wb_reg): type (0 off,
1 depth and stencil, 2 colour), Mali address of the target, pixel format, layout (0 linear), pitch in 8-byte units.
Its render list names each tile, then calls the polygon list of the tile's block; the snapshot is taken after the GP
job that filled those lists, in the model's own format (mali_plbu.h: draw state, triangle, link to a heap chunk,
end).

    python3 -I mali_dump.py summary JOB           GP: commands of both lists, render states, shaders found;
                                                  PP: frame registers and write-back targets
    python3 -I mali_dump.py tiles JOB             PP: triangles that each tile reaches (positions:vertex numbers)
    python3 -I mali_dump.py extract JOB OUTDIR    shaders as MBS1 files that Lima's lima_disasm reads
"""

import argparse
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path

MAGIC = b"MALIJOB1"
CORE_GP = 0
CORE_PP = 1
PAGE = 4096
HEADER = struct.Struct("<8s5I")
PAGE_RECORD = struct.Struct("<2I")

GP_VSCL_START = 0x00
GP_VSCL_END = 0x04
GP_PLBUCL_START = 0x08
GP_PLBUCL_END = 0x0C
PP_RSW = 0x04
# Render list commands (high word), as mali_pp.h names them, and the model's polygon list commands (mali_plbu.h).
PP_CMD_TILE = 0xB8000000
PP_CMD_CALL = 0xB0000000
PP_CMD_END = 0xBC000000
PLB_CMD_STATE = 0x80000000
PLB_CMD_TRIANGLE = 0x01000000
PLB_CMD_END = 0x02000000
PLB_CMD_LINK = 0x03000000
PLB_MAX_COMMANDS = 16  # in a block or a heap chunk
PLB_MAX_LIST_COMMANDS = 1 << 16  # in a whole list, links included
# Frame registers of a PP job in bank order (Lima's lima_pp_frame_reg).
PP_FRAME = (
    "render_list", "rsw_base", "unused_0", "flags", "clear_depth", "clear_stencil",
    "clear_color", "clear_color_1", "clear_color_2", "clear_color_3", "width", "height",
    "fragment_stack", "fragment_stack_size", "unused_1", "unused_2", "one", "supersampled_height",
    "dubya", "onscreen", "blocking", "scale", "channel_layout",
)  # fmt: skip
PP_WB_UNITS = (0x100, 0x200, 0x300)
WB_TYPES = {1: "depth/stencil", 2: "colour"}
# Lima's LIMA_PIXEL_FORMAT_* names for two of its values.
PIXEL_FORMATS = {0x00: "B5G6R5", 0x03: "B8G8R8A8"}

RSW_WORDS = 16
RSW_SHADER = 9
RSW_UNIFORMS = 11
RSW_TEXTURES = 12
RSW_AUX0 = 13
TEX_DESC_WORDS = 8  # up to the first texel address
TEXEL_FORMATS = {0x0E: "BGR565", 0x16: "RGBA8888"}
TEX_LAYOUTS = {0: "linear", 3: "16x16 blocks"}
GP_INSTR_SIZE = 16
# Entry of the attributes_address table that describes varying 0 (output of the vertex shader); the inputs come first.
GP_OUTPUTS = 16
# Commands followed before a list is taken for a loop.
MAX_COMMANDS = 1 << 16
# Core version word of an MBS1 shader chunk; lima_disasm skips it.
MBS_VERSION = 0


class SnapshotError(ValueError):
    """A snapshot that cannot be read, or a list or shader that leaves the mapped memory."""


@dataclass
class Snapshot:
    """One job start: the core's registers and the pages its MMU maps."""

    core: int
    command: int
    dte: int
    registers: list
    pages: dict  # Mali virtual page address -> (page table entry, 4096 bytes)

    def register(self, offset):
        """Register at a byte offset in the core's bank."""
        return self.registers[offset // 4]

    def read(self, va, size):
        """Bytes at a Mali virtual address; SnapshotError if any page in the range is not mapped."""
        out = bytearray()
        while size > 0:
            base = va & ~(PAGE - 1)
            if base not in self.pages:
                raise SnapshotError(f"0x{va:08x} is not mapped")
            offset = va - base
            n = min(size, PAGE - offset)
            out += self.pages[base][1][offset : offset + n]
            va += n
            size -= n
        return bytes(out)

    def words(self, va, count):
        """count 32-bit words at a Mali virtual address."""
        return list(struct.unpack(f"<{count}I", self.read(va, count * 4)))


def load(path):
    """Reads a snapshot file; SnapshotError if it is not one or is cut short."""
    data = Path(path).read_bytes()
    if len(data) < HEADER.size:
        raise SnapshotError(f"{path}: too short")
    magic, core, command, dte, nregs, npages = HEADER.unpack_from(data)
    if magic != MAGIC:
        raise SnapshotError(f"{path}: not a Mali job snapshot")
    pos = HEADER.size
    expected = pos + nregs * 4 + npages * (PAGE_RECORD.size + PAGE)
    if len(data) != expected:
        raise SnapshotError(f"{path}: {len(data)} bytes, header says {expected}")
    registers = list(struct.unpack_from(f"<{nregs}I", data, pos))
    pos += nregs * 4
    pages = {}
    for _ in range(npages):
        va, pte = PAGE_RECORD.unpack_from(data, pos)
        pos += PAGE_RECORD.size
        pages[va] = (pte, data[pos : pos + PAGE])
        pos += PAGE
    return Snapshot(core, command, dte, registers, pages)


def write(path, snapshot):
    """Writes a snapshot in the machine's format (used to build test snapshots)."""
    out = bytearray(
        HEADER.pack(MAGIC, snapshot.core, snapshot.command, snapshot.dte, len(snapshot.registers), len(snapshot.pages))
    )
    out += struct.pack(f"<{len(snapshot.registers)}I", *snapshot.registers)
    for va, (pte, content) in sorted(snapshot.pages.items()):
        out += PAGE_RECORD.pack(va, pte) + content.ljust(PAGE, b"\0")
    Path(path).write_bytes(out)


@dataclass(frozen=True)
class Command:
    """A two-word command of a VS or PLBU list, with its address."""

    va: int
    first: int
    second: int


def command_list(snapshot, start, end, stop=None):
    """Commands from start until end, following continues; stop(command) ends the list early when true."""
    commands = []
    va = start
    while va != end:
        if len(commands) >= MAX_COMMANDS:
            raise SnapshotError(f"list from 0x{start:08x} does not reach 0x{end:08x}")
        first, second = snapshot.words(va, 2)
        command = Command(va, first, second)
        commands.append(command)
        if stop and stop(command):
            break
        va = first if second >> 28 == 0xF else va + 8
    return commands


def vs_name(c):
    """Name of a VS list command, as Lima's parser tells them apart."""
    s = c.second
    if s & 0xFFFF0000 == 0:
        return "draw" if (c.first, s) != (0, 0) else "empty"
    if s & 0xFF0000FF == 0x10000040:
        return "shader_info"
    if s & 0xFF0000FF == 0x10000041:
        return "unknown1"
    if s & 0xFF0000FF == 0x10000042:
        return "varying_attribute_count"
    if s & 0xFF0000FF == 0x20000000:
        return "attributes_address"
    if s & 0xFF0000FF == 0x20000008:
        return "varyings_address"
    top = s >> 24
    return {
        0x30: "uniforms_address",
        0x40: "shader_address",
        0x50: "semaphore",
        0x60: "unknown2",
        0xF0: "continue",
    }.get(top, "unknown")


def plbu_name(c):
    """Name of a PLBU list command, as Lima's parser tells them apart."""
    s = c.second
    if s & 0xFFE00000 == 0:
        return "draw_arrays" if (c.first, s) != (0, 0) else "empty"
    if s & 0xFFE00000 == 0x00200000:
        return "draw_elements"
    if s & 0xFF000F00 == 0x10000100:
        return {
            0x100: "indexed_dest",
            0x101: "indices",
            0x102: "indexed_pt_size",
            0x103: "alloc_start",
            0x104: "alloc_end",
            0x105: "viewport_bottom",
            0x106: "viewport_top",
            0x107: "viewport_left",
            0x108: "viewport_right",
            0x109: "tiled_dimensions",
            0x10A: "unknown1",
            0x10B: "primitive_setup",
            0x10C: "block_step",
            0x10D: "low_prim_size",
            0x10E: "depth_range_near",
            0x10F: "depth_range_far",
        }.get(s & 0xFFF, "unknown")
    if s & 0xFF000000 == 0x28000000:
        return "array_address"
    if s == 0x20000000:
        return "block_table"
    if s == 0x50000000:
        return "end"
    return {0x3: "block_stride", 0x6: "semaphore", 0x7: "scissors", 0x8: "rsw_vertex_array", 0xF: "continue"}.get(
        s >> 28, "unknown"
    )


@dataclass
class Shader:
    """Shader code found in a job, with a note on how its end or size was checked."""

    kind: str  # "vertex" or "fragment"
    va: int
    code: bytes
    note: str = ""


@dataclass(frozen=True)
class Stream:
    """An attribute stream of a draw: address of its first vertex, stride in bytes, Lima's attribute type code
    (0x000 float, 0x101 16.16 fixed point, others in lima_draw.c), components."""

    va: int
    stride: int
    type: int
    components: int


@dataclass
class Draw:
    """What the VS list sets up for one draw: counts from varying_attribute_count, size of the uniforms in bytes,
    attribute streams, and the number of vertices the draw command gives."""

    shader: int = 0
    varyings: int = 0
    attributes: int = 0
    uniform_bytes: int = 0
    streams: list = field(default_factory=list)
    vertices: int = 0


@dataclass(frozen=True)
class Texture:
    """A texture descriptor of a render state: its address, texel format and layout codes, texel address."""

    descriptor: int
    format: int
    layout: int
    va: int


@dataclass
class GpJob:
    """What a GP job snapshot holds: both command lists, render states, shaders, and what could not be read."""

    vs: list
    plbu: list
    rsws: list = field(default_factory=list)  # (va, 16 words)
    uniforms: dict = field(default_factory=dict)  # RSW va -> fragment uniform bytes
    textures: dict = field(default_factory=dict)  # RSW va -> list of Texture
    shaders: list = field(default_factory=list)
    draws: list = field(default_factory=list)
    problems: list = field(default_factory=list)


@dataclass
class WriteBack:
    """One enabled write-back unit of a PP job."""

    unit: int
    type: int
    va: int
    pa: int | None  # physical address of the target through the MMU, None if unmapped
    pixel_format: int
    layout: int
    pitch: int  # bytes per line
    flags: int


@dataclass
class PpJob:
    """What a PP job snapshot holds: its frame registers by name and its enabled write-back units."""

    frame: dict
    writebacks: list
    problems: list = field(default_factory=list)


def physical(snapshot, va):
    """Physical address that the MMU gives a Mali virtual address, None if the page is not mapped."""
    page = snapshot.pages.get(va & ~(PAGE - 1))
    return None if page is None else (page[0] & ~(PAGE - 1)) | (va & (PAGE - 1))


def pp_job(snapshot):
    """Reads the frame registers and write-back units of a PP job snapshot."""
    if snapshot.core != CORE_PP:
        raise SnapshotError("not a PP job")
    job = PpJob({name: snapshot.register(4 * i) for i, name in enumerate(PP_FRAME)}, [])
    for unit, base in enumerate(PP_WB_UNITS):
        kind, va, fmt, _, layout, pitch, flags = (snapshot.register(base + 4 * i) for i in range(7))
        if not kind:
            continue
        pa = physical(snapshot, va)
        if pa is None:
            job.problems.append(f"write-back {unit}: target 0x{va:08x} is not mapped")
        job.writebacks.append(WriteBack(unit, kind, va, pa, fmt, layout, pitch * 8, flags))
    return job


def fragment_shader(snapshot, word):
    """Fragment shader at an RSW shader word: its instructions up to the one with no successor."""
    va = word & ~0x1F
    length = word & 0x1F
    code = bytearray()
    pos = va
    while True:
        if length == 0:
            raise SnapshotError(f"fragment shader at 0x{va:08x}: zero-length instruction")
        (ctrl,) = snapshot.words(pos, 1)
        if ctrl & 0x1F != length:
            raise SnapshotError(
                f"fragment shader at 0x{va:08x}: control word 0x{ctrl:08x} at 0x{pos:08x} says {ctrl & 0x1F} words,"
                f" {length} expected"
            )
        code += snapshot.read(pos, length * 4)
        pos += length * 4
        length = (ctrl >> 19) & 0x3F
        if length == 0:
            return Shader("fragment", va, bytes(code), "stop" if ctrl & 0x20 else "no stop bit on the last instruction")


def vertex_shader(snapshot, job, address, info):
    """Adds the shader of a shader_address command, once per address; info is the size shader_info gives."""
    size = (address.second & 0x0FFFFFFF) >> 12
    note = ""
    if info is not None and info != size:
        note = f"shader_info says {info} bytes"
        job.problems.append(f"vertex shader at 0x{address.first:08x}: {size} bytes, {note}")
    if any(s.va == address.first for s in job.shaders):
        return
    try:
        job.shaders.append(Shader("vertex", address.first, snapshot.read(address.first, size), note))
    except SnapshotError as e:
        job.problems.append(f"vertex shader: {e}")


def streams(snapshot, job, command):
    """Attribute streams of an attributes_address command: two words each, address then
    stride << 11 | type << 2 | (components - 1)."""
    count = (command.second & 0x0FFFFFFF) >> 17
    try:
        words = snapshot.words(command.first, 2 * count)
    except SnapshotError as e:
        job.problems.append(f"attributes: {e}")
        return []
    return [
        Stream(words[i], words[i + 1] >> 11, (words[i + 1] >> 2) & 0x1FF, (words[i + 1] & 3) + 1)
        for i in range(0, len(words), 2)
    ]


def fragment_uniforms(snapshot, rsw):
    """Fragment uniform bytes of a render state, None without uniforms. The size code c of word 11 gives
    8 << c bytes (Lima rounds the size up to that)."""
    word = rsw[RSW_UNIFORMS]
    if not word & ~0xF:
        return None
    (va,) = snapshot.words(word & ~0xF, 1)
    return snapshot.read(va, 8 << (word & 0xF))


def textures(snapshot, rsw):
    """Texture descriptors of a render state, one per sampler."""
    count = (rsw[RSW_AUX0] >> 14) & 0x3F
    if not count or not rsw[RSW_TEXTURES]:
        return []
    found = []
    for descriptor in snapshot.words(rsw[RSW_TEXTURES], count):
        words = snapshot.words(descriptor, TEX_DESC_WORDS)
        va = (((words[7] << 32 | words[6]) >> 30) << 6) & 0xFFFFFFFF
        found.append(Texture(descriptor, words[0] & 0x3F, (words[6] >> 13) & 3, va))
    return found


def _render_states(snapshot, job):
    """Adds the render states that the PLBU list names, with their uniforms, textures and fragment shaders."""
    seen = set()
    for c in job.plbu:
        # A command with RSW address 0 is skipped.
        if plbu_name(c) != "rsw_vertex_array" or c.first == 0 or c.first in seen:
            continue
        seen.add(c.first)
        try:
            rsw = snapshot.words(c.first, RSW_WORDS)
        except SnapshotError as e:
            job.problems.append(f"render state: {e}")
            continue
        job.rsws.append((c.first, rsw))
        try:
            uniforms = fragment_uniforms(snapshot, rsw)
            if uniforms is not None:
                job.uniforms[c.first] = uniforms
            job.textures[c.first] = textures(snapshot, rsw)
        except SnapshotError as e:
            job.problems.append(f"render state 0x{c.first:08x}: {e}")
        if rsw[RSW_SHADER] & ~0x1F in {s.va for s in job.shaders}:
            continue
        try:
            job.shaders.append(fragment_shader(snapshot, rsw[RSW_SHADER]))
        except SnapshotError as e:
            job.problems.append(str(e))


def gp_job(snapshot):
    """Follows both command lists of a GP job snapshot and collects its render states and shaders."""
    if snapshot.core != CORE_GP:
        raise SnapshotError("not a GP job")
    vs = command_list(snapshot, snapshot.register(GP_VSCL_START), snapshot.register(GP_VSCL_END))
    plbu = command_list(
        snapshot,
        snapshot.register(GP_PLBUCL_START),
        snapshot.register(GP_PLBUCL_END),
        stop=lambda c: plbu_name(c) == "end",
    )
    job = GpJob(vs, plbu)
    # Each draw is set up by the commands before it, shader address and shader info in either order.
    address = info = None
    draw = Draw()
    for c in vs:
        name = vs_name(c)
        if name == "shader_info":
            info = (((c.first & 0xFFFFF) >> 10) + 1) * GP_INSTR_SIZE
        elif name == "shader_address":
            address = c
            draw.shader = c.first
        elif name == "varying_attribute_count":
            draw.varyings = ((c.first & 0x00FFFFFF) >> 8) + 1
            draw.attributes = (c.first >> 24) + 1
        elif name == "uniforms_address":
            draw.uniform_bytes = (c.second & 0x0FFFFFFF) >> 12
        elif name == "attributes_address":
            draw.streams = streams(snapshot, job, c)
        elif name == "draw":
            draw.vertices = (c.first >> 24) | (c.second & 0xFF) << 8
            job.draws.append(draw)
            draw = Draw()
            if address is not None:
                vertex_shader(snapshot, job, address, info)
            address = info = None
    if address is not None:
        vertex_shader(snapshot, job, address, info)
    _render_states(snapshot, job)
    return job


def mbs1(shader):
    """The shader as an MBS1 file: CVER (vertex) or CFRA (fragment) holding the core version and a DBIN chunk."""
    tag = b"CVER" if shader.kind == "vertex" else b"CFRA"
    body = struct.pack("<I", MBS_VERSION) + b"DBIN" + struct.pack("<I", len(shader.code)) + shader.code
    inner = tag + struct.pack("<I", len(body)) + body
    return b"MBS1" + struct.pack("<I", len(inner)) + inner


@dataclass(frozen=True)
class Triangle:
    """A triangle command of a polygon list, with the draw state before it: render state, positions (16 bytes per
    vertex) and the three vertex numbers."""

    rsw: int
    positions: int
    vertices: tuple


def call_target(low):
    """Address of the polygon list that a render list call names (low word: 0xE0000002 | address >> 3)."""
    return ((low & 0x1FFFFFFC) << 3) & 0xFFFFFFFF


def polygon_list(snapshot, va):
    """Triangles of a polygon list in the model's format (mali_plbu.h), up to its end, across its links."""
    triangles, state, slot = [], None, 0
    for _ in range(PLB_MAX_LIST_COMMANDS):
        if slot == PLB_MAX_COMMANDS:
            raise SnapshotError(f"polygon list: no end or link within {PLB_MAX_COMMANDS} commands")
        low, high = snapshot.words(va, 2)
        op = high & 0xFF000000
        if op == PLB_CMD_LINK:
            va, slot = low, 0
            continue
        if op == PLB_CMD_END:
            return triangles
        if op & 0xF0000000 == PLB_CMD_STATE:
            state = (low, (high & 0x0FFFFFFF) << 4)
        elif op == PLB_CMD_TRIANGLE and state:
            triangles.append(Triangle(*state, (low & 0xFFFF, low >> 16, high & 0xFFFF)))
        else:
            raise SnapshotError(f"polygon list: command 0x{high:08x} 0x{low:08x} at 0x{va:08x}")
        va += 8
        slot += 1
    raise SnapshotError(f"polygon list: no end within {PLB_MAX_LIST_COMMANDS} commands")


def tile_lists(snapshot):
    """Triangles that each tile of a PP job's render list reaches through its calls, by tile (x, y)."""
    va = pp_job(snapshot).frame["render_list"]
    tiles, tile = {}, None
    for _ in range(MAX_COMMANDS):
        low, high = snapshot.words(va, 2)
        va += 8
        if high == PP_CMD_END:
            return tiles
        if high & 0xFF000000 == PP_CMD_TILE:
            tile = (high & 0xFF, (high >> 8) & 0xFF)
            tiles[tile] = []
        elif high == PP_CMD_CALL and tile is not None:
            tiles[tile] += polygon_list(snapshot, call_target(low))
        else:
            raise SnapshotError(f"render list: command 0x{high:08x} 0x{low:08x} at 0x{va - 8:08x}")
    raise SnapshotError("render list: no end")


def summary(snapshot):
    """Lines describing a snapshot: lists, render states, shaders, problems."""
    lines = [
        f"core {'GP' if snapshot.core == CORE_GP else 'PP'}, command 0x{snapshot.command:x}, "
        f"dte 0x{snapshot.dte:08x}, {len(snapshot.pages)} pages mapped"
    ]
    if snapshot.core == CORE_PP:
        job = pp_job(snapshot)
        lines += [f"{name} 0x{value:08x}" for name, value in job.frame.items() if not name.startswith("unused")]
        for wb in job.writebacks:
            pa = "unmapped" if wb.pa is None else f"0x{wb.pa:08x}"
            lines.append(
                f"write-back {wb.unit}: {WB_TYPES.get(wb.type, f'type {wb.type}')} at 0x{wb.va:08x} ({pa}), "
                f"format {PIXEL_FORMATS.get(wb.pixel_format, hex(wb.pixel_format))}, layout {wb.layout}, "
                f"pitch {wb.pitch} bytes, flags 0x{wb.flags:x}"
            )
        lines += [f"problem: {p}" for p in job.problems]
        return lines
    job = gp_job(snapshot)
    for title, commands, name in (("VS", job.vs, vs_name), ("PLBU", job.plbu, plbu_name)):
        lines.append(f"{title} list, {len(commands)} commands:")
        lines += [f"  0x{c.va:08x}  {c.first:08x} {c.second:08x}  {name(c)}" for c in commands]
    for va, rsw in job.rsws:
        lines.append(f"RSW 0x{va:08x}: " + " ".join(f"{w:08x}" for w in rsw))
        if va in job.uniforms:
            data = job.uniforms[va]
            halves = struct.unpack(f"<{len(data) // 2}H", data)
            lines.append("  fragment uniforms (16-bit words): " + " ".join(f"{h:04x}" for h in halves))
        for t in job.textures.get(va, []):
            lines.append(
                f"  texture at 0x{t.descriptor:08x}: {TEXEL_FORMATS.get(t.format, hex(t.format))}, "
                f"{TEX_LAYOUTS.get(t.layout, f'layout {t.layout}')}, texels at 0x{t.va:08x}"
            )
    for d in job.draws:
        lines.append(
            f"draw: shader 0x{d.shader:08x}, {d.vertices} vertices, {d.attributes} attributes, {d.varyings} varyings,"
            f" {d.uniform_bytes} bytes of uniforms; streams "
            + ", ".join(
                f"[{i}] 0x{t.va:08x} stride {t.stride} type 0x{t.type:x} x{t.components}"
                for i, t in enumerate(d.streams)
                if t.va
            )
        )
    for s in job.shaders:
        lines.append(f"{s.kind} shader 0x{s.va:08x}, {len(s.code)} bytes" + (f" ({s.note})" if s.note else ""))
    lines += [f"problem: {p}" for p in job.problems]
    return lines


def main(argv=None):
    """Command line; returns the exit status."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("summary")
    p.add_argument("job", type=Path)
    p = sub.add_parser("tiles")
    p.add_argument("job", type=Path)
    p = sub.add_parser("extract")
    p.add_argument("job", type=Path)
    p.add_argument("outdir", type=Path)
    args = parser.parse_args(argv)
    try:
        snapshot = load(args.job)
        if args.command == "summary":
            print("\n".join(summary(snapshot)))
            return 0
        if args.command == "tiles":
            for (x, y), triangles in sorted(tile_lists(snapshot).items(), key=lambda t: (t[0][1], t[0][0])):
                print(
                    f"tile {x} {y}: "
                    + " ".join(f"{t.positions:08x}:{','.join(map(str, t.vertices))}" for t in triangles)
                )
            return 0
        args.outdir.mkdir(parents=True, exist_ok=True)
        for s in gp_job(snapshot).shaders:
            path = args.outdir / f"{s.kind}-{s.va:08x}.mbs"
            path.write_bytes(mbs1(s))
            print(path)
    except SnapshotError as e:
        print(f"mali_dump: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
