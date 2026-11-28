#!/usr/bin/env python3
"""Link Windows CE MIPS COFF objects (clang --target=mipsel-windows-msvc) into a PE executable for the MediaNav.

Usage: pelink.py -o out.exe [--entry NAME] [--exports coredll-528.txt] [--stack BYTES] obj...

The image copies the header of a program the unit is known to run (Total Commander CE, cecmd.exe): fixed base
0x10000 without base relocations, R4000 machine, Windows CE GUI subsystem 2.0. Imports are taken by name from
COREDLL.dll; each one must appear in the export list of the unit's coredll, otherwise the link fails. Calls to an
import go through a thunk with the same shape as in cecmd.exe (lui/lw/jr through the import address table);
`__imp_NAME` references point to the table slot itself.
"""

from __future__ import annotations

import argparse
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path

MACHINE_R4000 = 0x166
IMAGE_BASE = 0x10000
SECTION_ALIGN = 0x1000
FILE_ALIGN = 0x200
HEADERS_SIZE = 0x400
SUBSYSTEM_WINDOWS_CE_GUI = 9
# Relocs stripped, executable, line numbers and local symbols stripped, 32-bit machine (as cecmd.exe).
FILE_CHARACTERISTICS = 0x010F
STACK_RESERVE, STACK_COMMIT = 0x10000, 0x1000
HEAP_RESERVE, HEAP_COMMIT = 0x100000, 0x1000
IMPORT_DLL = "COREDLL.dll"
DEFAULT_EXPORTS = Path(__file__).with_name("coredll-528.txt")

SCN_CNT_CODE = 0x20
SCN_CNT_INITIALIZED = 0x40
SCN_CNT_UNINITIALIZED = 0x80
SCN_LNK_INFO = 0x200
SCN_LNK_REMOVE = 0x800
SCN_LNK_COMDAT = 0x1000
SCN_LNK_NRELOC_OVFL = 0x01000000
SCN_MEM_EXECUTE = 0x20000000
SCN_MEM_READ = 0x40000000
SCN_MEM_WRITE = 0x80000000

REL_ABSOLUTE = 0x00
REL_REFWORD = 0x02
REL_JMPADDR = 0x03
REL_REFHI = 0x04
REL_REFLO = 0x05
REL_REFWORDNB = 0x22
REL_PAIR = 0x25

SYM_EXTERNAL = 2
SYM_STATIC = 3
SYM_LABEL = 6
SYM_FILE = 0x67
SYM_SECTION_CLASS = 0x68
COMDAT_ASSOCIATIVE = 5
COMDAT_NODUPLICATES = 1

# Instructions of an import thunk: lui $8, hi(slot); lw $8, lo(slot)($8); jr $8; nop.
THUNK_SIZE = 16


class LinkError(Exception):
    """The objects cannot be linked into a valid image."""


@dataclass
class Symbol:
    name: str
    value: int
    section: int  # 1-based section number, 0 undefined, negative special
    storage: int
    aux: bytes = b""


@dataclass
class Relocation:
    offset: int
    symbol: int
    type: int


@dataclass
class Section:
    name: str
    data: bytes
    size: int
    characteristics: int
    relocations: list[Relocation]
    kind: str = ""  # text, rdata, data, bss, or "" when dropped
    va: int = 0

    @property
    def alignment(self) -> int:
        code = (self.characteristics >> 20) & 0xF
        return 1 << (code - 1) if code else 16


@dataclass
class ObjectFile:
    path: str
    sections: list[Section]
    symbols: dict[int, Symbol]


@dataclass
class Image:
    """Laid out image, kept for inspection by the tests."""

    data: bytes
    entry: int
    symbols: dict[str, int] = field(default_factory=dict)
    imports: list[str] = field(default_factory=list)


def _name(raw: bytes, strings: bytes) -> str:
    if raw[:4] == b"\0\0\0\0":
        (offset,) = struct.unpack_from("<I", raw, 4)
        end = strings.index(b"\0", offset)
        return strings[offset:end].decode()
    return raw.rstrip(b"\0").decode()


def read_object(path: str, data: bytes) -> ObjectFile:
    """Parse a COFF object; only what a MIPS link needs."""
    machine, count, _, symtab, nsyms, opt_size, _ = struct.unpack_from("<HHIIIHH", data, 0)
    if machine != MACHINE_R4000:
        raise LinkError(f"{path}: machine 0x{machine:x}, expected R4000 (0x166)")
    string_table = data[symtab + 18 * nsyms :]
    sections = []
    for i in range(count):
        base = 20 + opt_size + 40 * i
        raw_name = data[base : base + 8]
        if raw_name.startswith(b"/"):
            offset = int(raw_name[1:].rstrip(b"\0"))
            name = string_table[offset : string_table.index(b"\0", offset)].decode()
        else:
            name = raw_name.rstrip(b"\0").decode()
        size, raw_ptr, reloc_ptr = struct.unpack_from("<III", data, base + 16)
        nrelocs, characteristics = struct.unpack_from("<HxxI", data, base + 32)
        if characteristics & SCN_LNK_NRELOC_OVFL:
            raise LinkError(f"{path}: section {name} has more than 65535 relocations")
        relocations = [Relocation(*struct.unpack_from("<IIH", data, reloc_ptr + 10 * r)) for r in range(nrelocs)]
        content = b"" if characteristics & SCN_CNT_UNINITIALIZED else data[raw_ptr : raw_ptr + size]
        sections.append(Section(name, content, size, characteristics, relocations))
    symbols = {}
    index = 0
    while index < nsyms:
        base = symtab + 18 * index
        value, number, _, storage, naux = struct.unpack_from("<IhHBB", data, base + 8)
        aux = data[base + 18 : base + 18 + 18 * naux]
        symbols[index] = Symbol(_name(data[base : base + 8], string_table), value, number, storage, aux)
        index += 1 + naux
    return ObjectFile(path, sections, symbols)


def _classify(obj: ObjectFile, section: Section) -> str:
    base = section.name.split("$", 1)[0]
    if section.characteristics & (SCN_LNK_REMOVE | SCN_LNK_INFO):
        if section.name == ".drectve" and section.data.strip(b" \0"):
            raise LinkError(f"{obj.path}: linker directives are not supported: {section.data!r}")
        return ""
    if base == ".debug":
        return ""
    if base == ".text" and section.characteristics & SCN_CNT_CODE:
        return "text"
    if base in (".rdata", ".rodata"):
        return "rdata"
    if base == ".data":
        return "data"
    if base == ".bss" or section.characteristics & SCN_CNT_UNINITIALIZED:
        return "bss"
    raise LinkError(f"{obj.path}: unsupported section {section.name}")


def _select_comdats(objects: list[ObjectFile]) -> None:
    """Keep the first definition of each COMDAT section; associative sections follow their parent."""
    seen: set[str] = set()
    associative: list[tuple[Section, Section]] = []
    for obj in objects:
        leaders: dict[int, Symbol] = {}
        selections: dict[int, tuple[int, int]] = {}
        for symbol in obj.symbols.values():
            if symbol.section <= 0:
                continue
            section = obj.sections[symbol.section - 1]
            if not section.characteristics & SCN_LNK_COMDAT:
                continue
            if symbol.storage == SYM_STATIC and symbol.aux and symbol.section not in selections:
                number, selection = struct.unpack_from("<H", symbol.aux, 12)[0], symbol.aux[14]
                selections[symbol.section] = (selection, number)
            elif symbol.section not in leaders:
                leaders[symbol.section] = symbol
        for number, (selection, parent) in selections.items():
            section = obj.sections[number - 1]
            if selection == COMDAT_ASSOCIATIVE:
                associative.append((section, obj.sections[parent - 1]))
                continue
            if number not in leaders:
                raise LinkError(f"{obj.path}: COMDAT section {section.name} without a symbol")
            key = leaders[number].name
            if key in seen:
                if selection == COMDAT_NODUPLICATES:
                    raise LinkError(f"{obj.path}: duplicate COMDAT {key}")
                section.kind = ""
            else:
                seen.add(key)
    for section, parent in associative:
        if not parent.kind:
            section.kind = ""


def _align(value: int, alignment: int) -> int:
    return (value + alignment - 1) // alignment * alignment


def _place(sections: list[Section], start: int) -> int:
    position = start
    for section in sections:
        position = _align(position, section.alignment)
        section.va = position
        position += section.size
    return position


def _sign16(value: int) -> int:
    return value - 0x10000 if value & 0x8000 else value


def _apply(obj: ObjectFile, section: Section, buffer: bytearray, offset: int, resolve: dict[int, int]) -> None:
    """Apply the relocations of a section copied at `buffer[offset:]` (section.va is its address)."""
    relocations = section.relocations
    for i, rel in enumerate(relocations):
        if rel.type in (REL_ABSOLUTE, REL_PAIR):
            continue
        target = resolve[rel.symbol]
        at = offset + rel.offset
        (word,) = struct.unpack_from("<I", buffer, at)
        if rel.type == REL_REFWORD:
            word = (word + target) & 0xFFFFFFFF
        elif rel.type == REL_REFWORDNB:
            word = (word + target - IMAGE_BASE) & 0xFFFFFFFF
        elif rel.type == REL_JMPADDR:
            destination = target + ((word & 0x03FFFFFF) << 2)
            here = section.va + rel.offset + 4
            if destination & 0xF0000000 != here & 0xF0000000 or destination & 3:
                raise LinkError(f"{obj.path}: jump target 0x{destination:x} out of reach")
            word = (word & 0xFC000000) | ((destination >> 2) & 0x03FFFFFF)
        elif rel.type == REL_REFHI:
            pair = relocations[i + 1] if i + 1 < len(relocations) else None
            if pair is None or pair.type != REL_PAIR or pair.offset != rel.offset:
                raise LinkError(f"{obj.path}: REFHI at 0x{rel.offset:x} without its PAIR")
            full = target + ((word & 0xFFFF) << 16) + _sign16(pair.symbol & 0xFFFF)
            word = (word & 0xFFFF0000) | (((full + 0x8000) >> 16) & 0xFFFF)
        elif rel.type == REL_REFLO:
            word = (word & 0xFFFF0000) | ((target + _sign16(word & 0xFFFF)) & 0xFFFF)
        else:
            raise LinkError(f"{obj.path}: unsupported relocation type 0x{rel.type:x} in {section.name}")
        struct.pack_into("<I", buffer, at, word)


def _thunk(slot: int) -> bytes:
    hi = ((slot + 0x8000) >> 16) & 0xFFFF
    lo = slot & 0xFFFF
    return struct.pack("<4I", 0x3C080000 | hi, 0x8D080000 | lo, 0x01000008, 0)


def _symbols(objects: list[ObjectFile]) -> tuple[dict[str, tuple[ObjectFile, Symbol]], set[str]]:
    """External definitions kept in the image, and names referenced without a definition in their object."""
    definitions: dict[str, tuple[ObjectFile, Symbol]] = {}
    undefined: set[str] = set()
    for obj in objects:
        for symbol in obj.symbols.values():
            if symbol.storage != SYM_EXTERNAL:
                continue
            if symbol.section > 0:
                if not obj.sections[symbol.section - 1].kind:
                    continue
                if symbol.name in definitions:
                    first = definitions[symbol.name][0].path
                    raise LinkError(f"{symbol.name} defined in {first} and {obj.path}")
                definitions[symbol.name] = (obj, symbol)
            elif symbol.section == 0:
                if symbol.value:
                    raise LinkError(f"{obj.path}: common symbol {symbol.name}, compile with -fno-common")
                undefined.add(symbol.name)
    return definitions, undefined


@dataclass
class _Imports:
    """Import tables: descriptor, lookup table, hint/name entries and DLL name in .rdata; address table in .data."""

    names: list[str]
    blob: bytearray = field(default_factory=bytearray)
    offsets: list[int] = field(default_factory=list)
    dll_offset: int = 0
    thunks_va: int = 0
    descriptor_va: int = 0
    iat_va: int = 0

    def __post_init__(self) -> None:
        for name in self.names:
            self.offsets.append(len(self.blob))
            self.blob += struct.pack("<H", 0) + name.encode() + b"\0"
            if len(self.blob) % 2:
                self.blob += b"\0"
        self.dll_offset = len(self.blob)
        self.blob += IMPORT_DLL.encode() + b"\0"

    @property
    def lookup_va(self) -> int:
        return self.descriptor_va + 40

    @property
    def names_va(self) -> int:
        return self.lookup_va + 4 * (len(self.names) + 1)

    @property
    def rdata_size(self) -> int:
        return self.names_va + len(self.blob) - self.descriptor_va if self.names else 0

    @property
    def iat_size(self) -> int:
        return 4 * (len(self.names) + 1) if self.names else 0

    def thunk(self, name: str) -> int:
        return self.thunks_va + THUNK_SIZE * self.names.index(name)

    def slot(self, name: str) -> int:
        return self.iat_va + 4 * self.names.index(name)

    def write(self, memory: bytearray) -> None:
        def at(va: int) -> int:
            return va - IMAGE_BASE

        for name in self.names:
            memory[at(self.thunk(name)) : at(self.thunk(name)) + THUNK_SIZE] = _thunk(self.slot(name))
        if not self.names:
            return
        descriptor = (at(self.lookup_va), 0, 0, at(self.names_va + self.dll_offset), at(self.iat_va))
        struct.pack_into("<5I", memory, at(self.descriptor_va), *descriptor)
        for i, offset in enumerate(self.offsets):
            struct.pack_into("<I", memory, at(self.lookup_va) + 4 * i, at(self.names_va) + offset)
            struct.pack_into("<I", memory, at(self.iat_va) + 4 * i, at(self.names_va) + offset)
        memory[at(self.names_va) : at(self.names_va) + len(self.blob)] = self.blob


def _layout(by_kind: dict[str, list[Section]], imports: _Imports) -> list[tuple[str, int, int, int, int]]:
    """Give every kept section and import table its address; returns (name, start, raw end, end, flags)."""
    text_va = IMAGE_BASE + SECTION_ALIGN
    imports.thunks_va = _align(_place(by_kind["text"], text_va), 4)
    text_end = imports.thunks_va + THUNK_SIZE * len(imports.names)
    rdata_va = _align(text_end, SECTION_ALIGN)
    imports.descriptor_va = _align(_place(by_kind["rdata"], rdata_va), 4)
    rdata_end = imports.descriptor_va + imports.rdata_size
    data_va = imports.iat_va = _align(rdata_end, SECTION_ALIGN)
    data_raw_end = _place(by_kind["data"], data_va + imports.iat_size)
    data_end = _place(by_kind["bss"], data_raw_end)
    layout = [
        (".text", text_va, text_end, text_end, SCN_CNT_CODE | SCN_MEM_EXECUTE | SCN_MEM_READ),
        (".rdata", rdata_va, rdata_end, rdata_end, SCN_CNT_INITIALIZED | SCN_MEM_READ),
        (".data", data_va, data_raw_end, data_end, SCN_CNT_INITIALIZED | SCN_MEM_READ | SCN_MEM_WRITE),
    ]
    return [item for item in layout if item[3] > item[1]]


def link(
    inputs: list[tuple[str, bytes]],
    exports: set[str],
    entry: str = "WinMainCRTStartup",
    stack_reserve: int = STACK_RESERVE,
) -> Image:
    """Link the objects; returns the PE image. stack_reserve: stack of the main thread, in bytes."""
    if stack_reserve < STACK_COMMIT or stack_reserve % SECTION_ALIGN:
        raise LinkError(f"stack reserve 0x{stack_reserve:x} is not a whole number of pages")
    objects = [read_object(path, data) for path, data in inputs]
    for obj in objects:
        for section in obj.sections:
            section.kind = _classify(obj, section)
    _select_comdats(objects)
    definitions, undefined = _symbols(objects)
    imports = _Imports(sorted({name.removeprefix("__imp_") for name in undefined if name not in definitions}))
    missing = [name for name in imports.names if name not in exports]
    if missing:
        raise LinkError("not exported by the unit's coredll: " + ", ".join(missing))
    if entry not in definitions:
        raise LinkError(f"entry point {entry} is not defined")

    kept = [(obj, s) for obj in objects for s in obj.sections if s.kind]
    # Grouped sections (.text$a, .text$b) are ordered by the part after '$', as the Microsoft linker does.
    by_kind = {
        kind: sorted((s for _, s in kept if s.kind == kind), key=lambda s: s.name.partition("$")[2])
        for kind in ("text", "rdata", "data", "bss")
    }
    layout = _layout(by_kind, imports)
    image_end = max(end for _, _, _, end, _ in layout)

    def address(name: str) -> int:
        if name in definitions:
            obj, symbol = definitions[name]
            return obj.sections[symbol.section - 1].va + symbol.value
        if name.startswith("__imp_"):
            return imports.slot(name.removeprefix("__imp_"))
        return imports.thunk(name)

    memory = bytearray(_align(image_end, SECTION_ALIGN) - IMAGE_BASE)
    for obj, section in kept:
        resolve = {}
        for index, symbol in obj.symbols.items():
            if symbol.section > 0 and obj.sections[symbol.section - 1].kind:
                resolve[index] = obj.sections[symbol.section - 1].va + symbol.value
            elif symbol.section >= 0 and symbol.storage == SYM_EXTERNAL:
                # Undefined here, or defined in a COMDAT section dropped in favour of another object's copy.
                resolve[index] = address(symbol.name)
        for rel in section.relocations:
            if rel.type not in (REL_ABSOLUTE, REL_PAIR) and rel.symbol not in resolve:
                name = obj.symbols[rel.symbol].name
                raise LinkError(f"{obj.path}: relocation against discarded or unknown symbol {name}")
        if section.kind != "bss":
            start = section.va - IMAGE_BASE
            memory[start : start + section.size] = section.data
            _apply(obj, section, memory, start, resolve)
    imports.write(memory)

    entry_va = address(entry)
    image = bytearray(_headers(layout, entry_va, image_end, imports, stack_reserve))
    for _, va, raw_end, _, _ in layout:
        raw = memory[va - IMAGE_BASE : raw_end - IMAGE_BASE]
        image += raw + bytes(_align(len(raw), FILE_ALIGN) - len(raw))
    return Image(bytes(image), entry_va, {name: address(name) for name in definitions}, imports.names)


def _headers(layout, entry_va: int, data_end: int, imports: _Imports, stack_reserve: int) -> bytes:
    dos = bytearray(0x40)
    dos[0:2] = b"MZ"
    pe_offset = 0x40
    struct.pack_into("<I", dos, 0x3C, pe_offset)
    file_header = struct.pack("<HHIIIHH", MACHINE_R4000, len(layout), 0, 0, 0, 224, FILE_CHARACTERISTICS)
    code_size = sum(_align(raw_end - va, FILE_ALIGN) for name, va, raw_end, _, _ in layout if name == ".text")
    init_size = sum(_align(raw_end - va, FILE_ALIGN) for name, va, raw_end, _, _ in layout if name != ".text")
    bases = {name: va for name, va, _, _, _ in layout}
    directories = [(0, 0)] * 16
    if imports.names:
        directories[1] = (imports.descriptor_va - IMAGE_BASE, 40)
        directories[12] = (imports.iat_va - IMAGE_BASE, imports.iat_size)
    optional = struct.pack(
        "<HBBIIIIIIIIIHHHHHHIIIIHHIIIIII",
        0x10B,
        0,
        0,
        code_size,
        init_size,
        0,
        entry_va - IMAGE_BASE,
        bases.get(".text", 0) - IMAGE_BASE if ".text" in bases else 0,
        bases.get(".rdata", bases.get(".data", IMAGE_BASE)) - IMAGE_BASE,
        IMAGE_BASE,
        SECTION_ALIGN,
        FILE_ALIGN,
        4,
        0,
        0,
        0,
        2,
        0,
        0,
        _align(data_end, SECTION_ALIGN) - IMAGE_BASE,
        HEADERS_SIZE,
        0,
        SUBSYSTEM_WINDOWS_CE_GUI,
        0,
        stack_reserve,
        STACK_COMMIT,
        HEAP_RESERVE,
        HEAP_COMMIT,
        0,
        16,
    )
    optional += b"".join(struct.pack("<II", *d) for d in directories)
    section_headers = b""
    file_pointer = HEADERS_SIZE
    for name, va, raw_end, virtual_end, characteristics in layout:
        raw_size = _align(raw_end - va, FILE_ALIGN)
        section_headers += struct.pack(
            "<8sIIIIIIHHI",
            name.encode(),
            virtual_end - va,
            va - IMAGE_BASE,
            raw_size,
            file_pointer if raw_size else 0,
            0,
            0,
            0,
            0,
            characteristics,
        )
        file_pointer += raw_size
    headers = bytes(dos) + b"PE\0\0" + file_header + optional + section_headers
    if len(headers) > HEADERS_SIZE:
        raise LinkError("headers do not fit")
    return headers + bytes(HEADERS_SIZE - len(headers))


def read_exports(path: Path) -> set[str]:
    """Export names, one per line, '#' starts a comment line."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return {line.strip() for line in lines if line.strip() and not line.startswith("#")}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("objects", nargs="+", type=Path)
    parser.add_argument("-o", "--output", type=Path, required=True)
    parser.add_argument("--entry", default="WinMainCRTStartup")
    parser.add_argument("--exports", type=Path, default=DEFAULT_EXPORTS)
    parser.add_argument(
        "--stack", type=lambda v: int(v, 0), default=STACK_RESERVE, help="stack reserve of the main thread, bytes"
    )
    args = parser.parse_args(argv)
    try:
        image = link(
            [(str(p), p.read_bytes()) for p in args.objects], read_exports(args.exports), args.entry, args.stack
        )
    except LinkError as error:
        print(f"pelink: {error}", file=sys.stderr)
        return 1
    args.output.write_bytes(image.data)
    print(f"{args.output}: {len(image.data)} bytes, entry 0x{image.entry:x}, {len(image.imports)} imports")
    return 0


if __name__ == "__main__":
    sys.exit(main())
