"""medianav/tools: the CE MIPS linker (pelink.py) and the QEMU harness (cerun.py).

Hand-made COFF objects cover each relocation and error path; when clang-20 and qemu-system-mipsel are present, the
real program is also compiled, linked and run.
"""

import importlib.util
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

MEDIANAV = Path(__file__).resolve().parents[1]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, MEDIANAV / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses look their module up while the class is created
    spec.loader.exec_module(module)
    return module


pelink = _load("pelink")
cerun = _load("cerun")
EXPORTS = pelink.read_exports(pelink.DEFAULT_EXPORTS)

TEXT = 0x60500020  # code, 16-byte alignment, execute, read
RDATA = 0x40300040
DATA = 0xC0300040
BSS = 0xC0300080
COMDAT_RDATA = 0x40101040


def coff(sections, symbols, machine=0x166):
    """Build a COFF object.

    sections: (name, characteristics, data or size for bss, [(offset, symbol index, type)]).
    symbols: (name, value, section number, storage class, aux bytes or None); aux takes one extra index.
    """
    header_size = 20 + 40 * len(sections)
    body = bytearray()
    headers = b""
    strings = bytearray(b"\0\0\0\0")

    def name_field(name, is_section):
        if len(name) <= 8:
            return name.encode().ljust(8, b"\0")
        offset = len(strings)
        strings.extend(name.encode() + b"\0")
        return (f"/{offset}".encode() if is_section else b"\0\0\0\0" + struct.pack("<I", offset)).ljust(8, b"\0")

    for name, characteristics, data, relocations in sections:
        raw = b"" if isinstance(data, int) else data
        size = data if isinstance(data, int) else len(data)
        raw_ptr = header_size + len(body) if raw else 0
        body += raw
        reloc_ptr = header_size + len(body) if relocations else 0
        for offset, index, kind in relocations:
            body += struct.pack("<IIH", offset, index, kind)
        headers += struct.pack(
            "<8sIIIIIIHHI",
            name_field(name, True),
            0,
            0,
            size,
            raw_ptr,
            reloc_ptr,
            0,
            len(relocations),
            0,
            characteristics,
        )
    symtab = header_size + len(body)
    table = b""
    count = 0
    for name, value, section, storage, aux in symbols:
        table += name_field(name, False) + struct.pack("<IhHBB", value, section, 0, storage, 1 if aux else 0)
        count += 1
        if aux:
            table += aux.ljust(18, b"\0")
            count += 1
    struct.pack_into("<I", strings, 0, len(strings))
    header = struct.pack("<HHIIIHH", machine, len(sections), 0, symtab, count, 0, 0)
    return header + headers + bytes(body) + table + bytes(strings)


def comdat_aux(number=0, selection=2):
    return struct.pack("<IHHIHB", 0, 0, 0, 0, number, selection)


def words(*values):
    return struct.pack(f"<{len(values)}I", *values)


ENTRY_SYMBOLS = [(".text", 0, 1, 3, None), ("WinMainCRTStartup", 0, 1, 2, None)]


def link(*objects, exports=EXPORTS, entry="WinMainCRTStartup"):
    return pelink.link([(f"o{i}.obj", data) for i, data in enumerate(objects)], exports, entry)


def section_table(image):
    pe = struct.unpack_from("<I", image.data, 0x3C)[0]
    count = struct.unpack_from("<H", image.data, pe + 6)[0]
    return [struct.unpack_from("<8sIIII", image.data, pe + 248 + 40 * i) for i in range(count)]


def va_bytes(image, address, size):
    """Bytes of the linked file at a virtual address."""
    for _, _, rva, raw_size, raw_ptr in section_table(image):
        if rva <= address - pelink.IMAGE_BASE < rva + raw_size:
            start = raw_ptr + address - pelink.IMAGE_BASE - rva
            return image.data[start : start + size]
    raise AssertionError(hex(address))


def word_at(image, address):
    return struct.unpack("<I", va_bytes(image, address, 4))[0]


def headers(image):
    pe = struct.unpack_from("<I", image.data, 0x3C)[0]
    file_header = struct.unpack_from("<HHIIIHH", image.data, pe + 4)
    optional = struct.unpack_from("<HBBIIIIIIIIIHHHHHHIIIIHHIIIIII", image.data, pe + 24)
    directories = struct.unpack_from("<32I", image.data, pe + 24 + 96)
    return file_header, optional, directories


def test_headers_follow_the_model_of_total_commander():
    obj = coff([(".text", TEXT, words(0x03E00008, 0), [])], ENTRY_SYMBOLS)
    image = link(obj)
    file_header, optional, directories = headers(image)
    machine, count, stamp, _, _, optional_size, characteristics = file_header
    assert (machine, count, stamp, optional_size, characteristics) == (0x166, 1, 0, 224, 0x10F)
    magic, entry, base, section_align, file_align = optional[0], optional[6], optional[9], optional[10], optional[11]
    assert (magic, entry, base, section_align, file_align) == (0x10B, 0x1000, 0x10000, 0x1000, 0x200)
    os_version, subsystem_version = optional[12:14], optional[16:18]
    assert (os_version, subsystem_version) == ((4, 0), (2, 0))
    assert optional[19:24] == (0x2000, 0x400, 0, 9, 0)  # image size, headers, checksum, CE GUI, no DLL flags
    assert optional[24:30] == (0x10000, 0x1000, 0x100000, 0x1000, 0, 16)
    assert directories[10:12] == (0, 0)  # no base relocations: the image is never moved
    assert image.imports == []


@pytest.mark.parametrize("reserve", [0x10000, 0x100000])
def test_stack_reserve_of_the_main_thread(reserve):
    obj = coff([(".text", TEXT, words(0x03E00008, 0), [])], ENTRY_SYMBOLS)
    _, optional, _ = headers(pelink.link([("o.obj", obj)], EXPORTS, stack_reserve=reserve))
    assert optional[24:26] == (reserve, 0x1000)


@pytest.mark.parametrize("reserve", [0x800, 0x10800])
def test_stack_reserve_must_be_whole_pages(reserve):
    obj = coff([(".text", TEXT, words(0x03E00008, 0), [])], ENTRY_SYMBOLS)
    with pytest.raises(pelink.LinkError, match="whole number of pages"):
        pelink.link([("o.obj", obj)], EXPORTS, stack_reserve=reserve)


def test_imports_go_through_thunks_and_the_address_table():
    # jal GetTickCount ; lw $2, __imp_GetTickCount
    text = words(0x0C000000, 0, 0x3C020000, 0x8C420000, 0x03E00008, 0)
    symbols = [*ENTRY_SYMBOLS, ("GetTickCount", 0, 0, 2, None), ("__imp_GetTickCount", 0, 0, 2, None)]
    relocations = [(0, 2, pelink.REL_JMPADDR), (8, 3, pelink.REL_REFHI), (8, 0, pelink.REL_PAIR)]
    relocations.append((12, 3, pelink.REL_REFLO))
    image = link(coff([(".text", TEXT, text, relocations)], symbols))
    assert image.imports == ["GetTickCount"]
    _, _, directories = headers(image)
    import_rva, iat_rva, iat_size = directories[2], directories[24], directories[25]
    assert iat_size == 8
    slot = pelink.IMAGE_BASE + iat_rva
    thunk = 0x11000 + 24
    assert word_at(image, 0x11000) == 0x0C000000 | (thunk >> 2)
    hi, lo = word_at(image, 0x11008) & 0xFFFF, word_at(image, 0x1100C) & 0xFFFF
    assert (hi << 16) + (lo - 0x10000 if lo & 0x8000 else lo) == slot
    assert word_at(image, thunk + 8) == 0x01000008  # jr $8
    lookup, _, _, dll_name, iat = struct.unpack("<5I", va_bytes(image, pelink.IMAGE_BASE + import_rva, 20))
    assert iat == iat_rva
    assert va_bytes(image, pelink.IMAGE_BASE + dll_name, 12) == b"COREDLL.dll\0"
    hint_name = word_at(image, pelink.IMAGE_BASE + lookup)
    assert va_bytes(image, pelink.IMAGE_BASE + hint_name, 15) == b"\0\0GetTickCount\0"


def test_refhi_carries_when_the_low_half_is_negative():
    # Data padded so that the symbol lands at low half >= 0x8000: lui must be one above the raw high half.
    text = words(0x3C020000, 0x24420000, 0x03E00008, 0)
    symbols = [*ENTRY_SYMBOLS, (".data", 0, 2, 3, None), ("target", 0x9000, 2, 2, None)]
    relocations = [(0, 3, pelink.REL_REFHI), (0, 0x10, pelink.REL_PAIR), (4, 3, pelink.REL_REFLO)]
    sections = [(".text", TEXT, text, relocations), (".data", DATA, bytes(0x9010), [])]
    image = link(coff(sections, symbols))
    address = image.symbols["target"]
    assert address & 0x8000
    hi, lo = word_at(image, 0x11000) & 0xFFFF, word_at(image, 0x11004) & 0xFFFF
    # REFHI includes the PAIR addend (0x10); REFLO has none here.
    assert hi == ((address + 0x10 + 0x8000) >> 16) & 0xFFFF
    assert hi == (address >> 16) + 1
    assert lo == address & 0xFFFF


def test_words_and_image_relative_words():
    data = words(4, 8)
    symbols = [*ENTRY_SYMBOLS, (".data", 0, 2, 3, None)]
    sections = [
        (".text", TEXT, words(0x03E00008, 0), []),
        (".data", DATA, data, [(0, 2, pelink.REL_REFWORD), (4, 2, pelink.REL_REFWORDNB)]),
    ]
    image = link(coff(sections, symbols))
    data_va = pelink.IMAGE_BASE + section_table(image)[-1][2]
    assert word_at(image, data_va) == data_va + 4
    assert word_at(image, data_va + 4) == data_va - pelink.IMAGE_BASE + 8


def test_comdat_copies_are_kept_once_and_bss_takes_no_file_space():
    def obj(entry):
        symbols = [
            (".text", 0, 1, 3, None),
            *([("WinMainCRTStartup", 0, 1, 2, None)] if entry else []),
            (".rdata", 0, 2, 3, comdat_aux()),
            ("??_C@hello", 0, 2, 2, None),
            (".rdata", 0, 3, 3, comdat_aux(2, 5)),
            (".bss", 0, 4, 3, None),
        ]
        text = words(0x3C020000, 0x24420000, 0x03E00008, 0)
        hello = 4 if entry else 3  # the aux record of .rdata takes an index
        relocations = [(0, hello, pelink.REL_REFHI), (0, 0, pelink.REL_PAIR), (4, hello, pelink.REL_REFLO)]
        return coff(
            [
                (".text", TEXT, text, relocations),
                (".rdata", COMDAT_RDATA, b"hello\0", []),
                (".rdata$assoc", COMDAT_RDATA, b"x", []),
                (".bss", BSS, 0x100, []),
            ],
            symbols,
        )

    image = link(obj(True), obj(False))
    assert image.data.count(b"hello\0") == 1
    _, optional, _ = headers(image)
    name, virtual_size, _, raw_size, raw_ptr = section_table(image)[-1]
    assert (name.rstrip(b"\0"), virtual_size, raw_size, raw_ptr) == (b".data", 0x200, 0, 0)  # one .bss per object
    assert optional[19] == 0x4000


def test_associative_section_follows_a_dropped_parent():
    def obj(with_entry):
        symbols = [
            (".text", 0, 1, 3, None),
            *([("WinMainCRTStartup", 0, 1, 2, None)] if with_entry else []),
            (".rdata", 0, 2, 3, comdat_aux()),
            ("shared", 0, 2, 2, None),
            (".rdata", 0, 3, 3, comdat_aux(2, 5)),
        ]
        return coff(
            [
                (".text", TEXT, words(0x03E00008, 0), []),
                (".rdata", COMDAT_RDATA, b"A", []),
                (".rdata$z", COMDAT_RDATA, b"ZZZZ" if with_entry else b"YYYY", []),
            ],
            symbols,
        )

    image = link(obj(True), obj(False))
    assert b"ZZZZ" in image.data and b"YYYY" not in image.data


def test_grouped_sections_are_ordered_after_the_dollar():
    symbols = [*ENTRY_SYMBOLS, (".rdata", 0, 2, 3, None), (".rdata", 0, 3, 3, None)]
    sections = [
        (".text", TEXT, words(0x03E00008, 0), []),
        (".rdata$b", RDATA, b"BBBB", []),
        (".rdata$a", RDATA, b"AAAA", []),
    ]
    image = link(coff(sections, symbols))
    assert image.data.index(b"AAAA") < image.data.index(b"BBBB")


def test_dropped_sections():
    symbols = [*ENTRY_SYMBOLS]
    sections = [
        (".text", TEXT, words(0x03E00008, 0), []),
        (".llvm_addrsig", 0x00100800, b"\x01", []),
        (".drectve", 0x00100A00, b"  ", []),
        (".debug$S", 0x42100040, b"debug!", []),
    ]
    image = link(coff(sections, symbols))
    assert b"debug!" not in image.data


@pytest.mark.parametrize(
    ("objects", "message"),
    [
        ([coff([(".text", TEXT, words(0), [])], ENTRY_SYMBOLS, machine=0x14C)], "expected R4000"),
        ([coff([(".text", TEXT, words(0), [])], [*ENTRY_SYMBOLS, ("Nope", 0, 0, 2, None)])], "Nope"),
        ([coff([(".text", TEXT, words(0), [])], [(".text", 0, 1, 3, None)])], "entry point"),
        ([coff([(".text", TEXT, words(0), [])], [*ENTRY_SYMBOLS, ("c", 4, 0, 2, None)])], "common symbol"),
        ([coff([(".pdata", 0x40300040, words(0), [])], [])], "unsupported section"),
        ([coff([(".drectve", 0x00100A00, b"/DEFAULTLIB:x", [])], [])], "directives"),
        (
            [
                coff([(".text", TEXT, words(0), [])], ENTRY_SYMBOLS),
                coff([(".text", TEXT, words(0), [])], ENTRY_SYMBOLS),
            ],
            "defined in",
        ),
        ([coff([(".text", TEXT, words(0), [(0, 0, pelink.REL_REFHI)])], ENTRY_SYMBOLS)], "without its PAIR"),
        ([coff([(".text", TEXT, words(0), [(0, 0, 0x0B)])], ENTRY_SYMBOLS)], "unsupported relocation"),
        (
            [
                coff(
                    [(".text", TEXT, words(0x0C000000 | 0x3FFFFFF), [(0, 0, pelink.REL_JMPADDR)])],
                    ENTRY_SYMBOLS,
                )
            ],
            "out of reach",
        ),
        (
            [
                coff(
                    [(".text", TEXT, words(0), [(0, 2, pelink.REL_REFWORD)]), (".rdata", COMDAT_RDATA, b"x", [])],
                    [*ENTRY_SYMBOLS, (".rdata", 0, 2, 3, comdat_aux())],
                )
            ],
            "without a symbol",
        ),
    ],
)
def test_link_errors(objects, message):
    with pytest.raises(pelink.LinkError, match=message):
        link(*objects)


def test_duplicate_comdat_with_no_duplicates_selection():
    def obj():
        return coff(
            [(".text", TEXT, words(0), []), (".rdata", COMDAT_RDATA, b"x", [])],
            [(".text", 0, 1, 3, None), (".rdata", 0, 2, 3, comdat_aux(0, 1)), ("only", 0, 2, 2, None)],
        )

    with pytest.raises(pelink.LinkError, match="duplicate COMDAT"):
        link(coff([(".text", TEXT, words(0), [])], ENTRY_SYMBOLS), obj(), obj())


def test_relocation_against_a_discarded_section():
    sections = [(".text", TEXT, words(0), [(0, 2, pelink.REL_REFWORD)]), (".debug$S", 0x42100040, b"d", [])]
    symbols = [*ENTRY_SYMBOLS, (".debug$S", 0, 2, 3, None)]
    with pytest.raises(pelink.LinkError, match="discarded"):
        link(coff(sections, symbols))


def test_too_many_relocations_and_long_section_names():
    obj = bytearray(coff([(".text$averylongname", TEXT | 0x01000000, words(0), [])], ENTRY_SYMBOLS))
    with pytest.raises(pelink.LinkError, match="65535"):
        link(bytes(obj))


def test_main_writes_the_image_or_reports(tmp_path, capsys):
    good = tmp_path / "good.obj"
    good.write_bytes(coff([(".text", TEXT, words(0x03E00008, 0), [])], ENTRY_SYMBOLS))
    out = tmp_path / "out.exe"
    assert pelink.main(["-o", str(out), str(good)]) == 0
    assert out.read_bytes()[:2] == b"MZ"
    assert pelink.main(["-o", str(out), "--stack", "0x200000", str(good)]) == 0
    pe = struct.unpack_from("<I", out.read_bytes(), 0x3C)[0]
    assert struct.unpack_from("<I", out.read_bytes(), pe + 24 + 72)[0] == 0x200000
    bad = tmp_path / "bad.obj"
    bad.write_bytes(coff([(".text", TEXT, words(0), [])], [*ENTRY_SYMBOLS, ("Missing", 0, 0, 2, None)]))
    assert pelink.main(["-o", str(out), str(bad)]) == 1
    assert "Missing" in capsys.readouterr().err


def test_load_pe_maps_sections_and_imports():
    text = words(0x0C000000, 0)
    symbols = [*ENTRY_SYMBOLS, ("GetTickCount", 0, 0, 2, None)]
    image = link(coff([(".text", TEXT, text, [(0, 2, pelink.REL_JMPADDR)])], symbols))
    loaded = cerun.load_pe(image.data)
    assert loaded.base == 0x10000 and loaded.entry == image.entry
    assert list(loaded.imports.values()) == ["GetTickCount"]
    with pytest.raises(cerun.RunError, match="not a PE"):
        cerun.load_pe(b"MZ" + bytes(0x3A) + struct.pack("<I", 0x40) + b"XX\0\0")
    other = bytearray(image.data)
    struct.pack_into("<H", other, 0x44, 0x14C)
    with pytest.raises(cerun.RunError, match="R4000"):
        cerun.load_pe(bytes(other))


TOOLS = all(shutil.which(tool) for tool in ("clang-20", "lld-link-20", "llvm-dlltool-20", "make"))
QEMU = shutil.which("qemu-system-mipsel")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    if not TOOLS:
        pytest.skip("clang-20, lld-link-20 or llvm-dlltool-20 missing")
    build = tmp_path_factory.mktemp("medianav-build")
    subprocess.run(["make", "-s", "-C", str(MEDIANAV), f"BUILD={build}"], check=True, capture_output=True)
    return build


@pytest.mark.skipif(not shutil.which("make"), reason="make missing")
def test_key_leaves_out_the_virtual_unit_programs(tmp_path):
    """micomtest writes MICOM items: it must never reach the USB key, not even as the hook."""
    dry = ["make", "-n", "-C", str(MEDIANAV), f"BUILD={tmp_path}", "key"]
    output = subprocess.run(dry, check=True, capture_output=True, text=True).stdout
    copies = [line for line in output.splitlines() if line.startswith("cp ")]
    assert copies and all("micomtest" not in line for line in copies)
    assert any("winprobe.exe" in line for line in copies)
    assert any("values_file.py write" in line and "values.txt" in line for line in output.splitlines())
    refused = subprocess.run([*dry, "HOOK=micomtest"], check=False, capture_output=True, text=True)
    assert refused.returncode != 0
    assert "HOOK=micomtest is not one of UNIT_PROGRAMS" in refused.stderr


@pytest.mark.parametrize("program", ["hello", "selftest", "probe", "dump", "winprobe", "dash", "gltest"])
def test_real_program_links_against_the_unit_coredll(built, program):
    image = (built / "mips" / f"{program}.exe").read_bytes()
    loaded = cerun.load_pe(image)
    assert set(loaded.imports.values()) <= EXPORTS
    assert (built / "desktop" / f"{program}.exe").read_bytes()[:2] == b"MZ"


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
@pytest.mark.parametrize(
    ("script", "last"),
    [([(cerun.WM_LBUTTONDOWN, 1, (240 << 16) | 400)], "tap"), ([(cerun.WM_TIMER, 1, 0)], "timeout")],
)
def test_real_program_runs_in_qemu(built, script, last):
    report = cerun.run(built / "mips" / "hello.exe", script, "\\MD\\hello.exe")
    assert report.exit_code == 0
    assert report.texts == ["dCipher", "800x480, paint 1, tap to close"]
    log = report.files["\\MD\\hello.log"].decode().splitlines()
    assert [line.split(" ", 1)[1] for line in log] == [
        "start",
        "window created",
        "800x480, paint 1, tap to close",
        last,
        "exit",
    ]


# What the C source of selftest.c computes; the desktop build under Wine writes the same lines.
SELFTEST_LOG = [
    "selftest start",
    "big 10 45001 59998",
    "greetings hello world",
    "ops 14 49 -7",
    "alpha beta gamma",
    "switch 101 300 93 49",
    "switch 400 33 2 -101",
    "switch default -1",
    "data 8 81",
    "block 136",
    "varargs 1 -2 3 -4 5 -6 7 beef",
    "selftest done",
]


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
@pytest.mark.parametrize(
    ("module_path", "log_path"),
    [("\\MD\\selftest.exe", "\\MD\\selftest.log"), ("\\MD\\run\\st", "\\MD\\run\\st.log"), ("", "\\MD\\selftest.log")],
)
def test_selftest_relocations_give_the_values_of_the_source(built, module_path, log_path):
    report = cerun.run(built / "mips" / "selftest.exe", [], module_path)
    assert report.exit_code == 0
    log = report.files[log_path].decode().splitlines()
    assert [line.split(" ", 1)[1] for line in log] == SELFTEST_LOG


class MemGdb:
    """Guest memory without QEMU, for the emulated API alone."""

    def __init__(self):
        self.memory = bytearray(0x10000)

    def read(self, address, size):
        return bytes(self.memory[address : address + size])

    def write(self, address, data):
        self.memory[address : address + len(data)] = data


def fake_ce(inputs=None, registry=None):
    gdb = MemGdb()
    return gdb, cerun.FakeCE(gdb, [], "\\MD\\probe.exe", inputs, registry)


def put_wide(gdb, address, text):
    gdb.write(address, (text + "\0").encode("utf-16-le"))
    return address


def test_model_files_are_created_only_in_the_program_folder_and_read_only_handles_stay_read_only():
    gdb, ce = fake_ce({"\\MD\\probe.dat": bytes(1024), "\\Windows\\a.dll": bytes(8)})
    with pytest.raises(cerun.RunError, match="outside the program's folder"):
        ce.CreateFileW([put_wide(gdb, 0x100, "\\Windows\\x.txt"), cerun.GENERIC_WRITE, 0, 0, 2, 0x80, 0])
    with pytest.raises(cerun.RunError, match="outside the program's folder"):
        ce.CreateFileW([put_wide(gdb, 0x100, "\\Windows\\a.dll"), cerun.GENERIC_WRITE, 0, 0, 3, 0x80, 0])
    with pytest.raises(cerun.RunError, match="outside the program's folder"):
        ce.CreateFileW([put_wide(gdb, 0x100, "\\MDX\\a.txt"), cerun.GENERIC_WRITE, 0, 0, 2, 0x80, 0])
    assert ce.CreateFileW([put_wide(gdb, 0x100, "\\Windows\\a.dll"), cerun.GENERIC_READ, 3, 0, 3, 0x80, 0]) > 0
    assert ce.CreateFileW([put_wide(gdb, 0x100, "\\MD\\sub\\a.txt"), cerun.GENERIC_WRITE, 0, 0, 2, 0x80, 0]) > 0
    assert ce.CreateFileW([put_wide(gdb, 0x100, "\\MD\\none"), cerun.GENERIC_READ, 0, 0, 3, 0x80, 0]) == 0xFFFFFFFF
    assert ce.GetLastError([]) == cerun.ERROR_FILE_NOT_FOUND
    handle = ce.CreateFileW([put_wide(gdb, 0x100, "\\MD\\probe.dat"), cerun.GENERIC_READ, 0, 0, 3, 0x80, 0])
    with pytest.raises(cerun.RunError, match="without GENERIC_WRITE"):
        ce.WriteFile([handle, 0x400, 4, 0, 0])
    assert ce.GetFileSize([handle, 0x300]) == 1024
    written = ce.CreateFileW([put_wide(gdb, 0x100, "\\MD\\out.txt"), cerun.GENERIC_WRITE, 0, 0, 4, 0x80, 0])
    with pytest.raises(cerun.RunError, match="without GENERIC_READ"):
        ce.ReadFile([written, 0x400, 4, 0, 0])
    assert ce.CloseHandle([written]) == 1
    assert ce.CloseHandle([written]) == 0


def test_model_unbuffered_reads_must_be_whole_sectors():
    gdb, ce = fake_ce({"\\MD\\probe.dat": bytes(range(256)) * 8})
    handle = ce.CreateFileW([put_wide(gdb, 0x100, "\\MD\\probe.dat"), cerun.GENERIC_READ, 0, 0, 3, 0x20000000, 0])
    assert ce.ReadFile([handle, 0x1000, 100, 0x200, 0]) == 0
    assert ce.GetLastError([]) == cerun.ERROR_INVALID_PARAMETER
    assert ce.ReadFile([handle, 0x1000, 512, 0x200, 0]) == 1
    assert ce.u32(0x200) == 512
    assert gdb.read(0x1000, 4) == bytes(range(4))
    assert ce.ReadFile([handle, 0x1000, 2048, 0, 0]) == 1  # past the end: what is left
    assert ce.positions[handle] == 2048


def test_model_registry_is_opened_with_a_zero_mask_and_reports_sizes():
    registry = {cerun.HKEY_LOCAL_MACHINE: cerun.Key(values=[("Big", 3, bytes(64))], keys={"A": cerun.Key()})}
    gdb, ce = fake_ce(registry=registry)
    with pytest.raises(cerun.RunError, match="CE wants 0"):
        ce.RegOpenKeyExW([cerun.HKEY_LOCAL_MACHINE, put_wide(gdb, 0x100, "A"), 0, 0x20019, 0x200])
    assert ce.RegOpenKeyExW([cerun.HKEY_LOCAL_MACHINE, put_wide(gdb, 0x100, "A\\B"), 0, 0, 0x200]) == 2
    assert ce.RegOpenKeyExW([cerun.HKEY_LOCAL_MACHINE, put_wide(gdb, 0x100, "A"), 0, 0, 0x200]) == 0
    sub = ce.u32(0x200)
    assert ce.RegEnumKeyExW([sub, 0, 0x300, 0x204, 0, 0, 0, 0]) == cerun.ERROR_NO_MORE_ITEMS
    assert ce.RegCloseKey([sub]) == 0
    assert ce.RegCloseKey([sub]) == cerun.ERROR_INVALID_PARAMETER
    with pytest.raises(cerun.RunError, match="not open"):
        ce.RegEnumKeyExW([sub, 0, 0x300, 0x204, 0, 0, 0, 0])
    gdb.write(0x204, struct.pack("<I", 1))  # room for the NUL only
    assert ce.RegEnumKeyExW([cerun.HKEY_LOCAL_MACHINE, 0, 0x300, 0x204, 0, 0, 0, 0]) == cerun.ERROR_MORE_DATA
    gdb.write(0x204, struct.pack("<II", 16, 8))  # name capacity, data capacity
    assert ce.RegEnumValueW([cerun.HKEY_LOCAL_MACHINE, 0, 0x300, 0x204, 0, 0x210, 0x400, 0x208]) == 234
    assert ce.u32(0x208) == 64  # size needed


def test_model_system_structures_must_have_their_ce_sizes():
    gdb, ce = fake_ce()
    gdb.write(0x100, struct.pack("<I", 148))  # OSVERSIONINFOA
    assert ce.GetVersionExW([0x100]) == 0
    gdb.write(0x100, struct.pack("<I", 276))
    assert ce.GetVersionExW([0x100]) == 1
    assert struct.unpack_from("<4I", gdb.memory, 0x104) == cerun.VERSION
    gdb.write(0x200, struct.pack("<I", 64))  # 64-bit MEMORYSTATUS
    with pytest.raises(cerun.RunError, match="dwLength"):
        ce.GlobalMemoryStatus([0x200])
    with pytest.raises(cerun.RunError, match="only FOLDER"):
        ce.FindFirstFileW([put_wide(gdb, 0x100, "\\MD\\*.exe"), 0x300])
    assert ce.FindFirstFileW([put_wide(gdb, 0x100, "\\Windows\\*"), 0x300]) == 0xFFFFFFFF
    assert ce.FindClose([0x999]) == 0
    assert ce.VirtualAlloc([0, 100, 0x1000, 4]) == cerun.HEAP_BASE
    assert ce.VirtualAlloc([0, 100, 0x1000, 4]) == cerun.HEAP_BASE + 0x10000


def sectors(count, wrong=()):
    return b"".join(struct.pack("<I", 9999 if i in wrong else i) + bytes([0xA5]) * 508 for i in range(count))


def nested(depth):
    key = cerun.Key(values=[("Leaf", cerun.REG_DWORD, struct.pack("<I", depth))])
    for level in reversed(range(depth)):
        key = cerun.Key(keys={f"L{level}": key})
    return key


PROBE_REGISTRY = {
    cerun.HKEY_LOCAL_MACHINE: cerun.Key(
        values=[
            ("Path", cerun.REG_SZ, cerun.sz('C:\\a "b"')),
            ("Expand", 2, cerun.sz("%x%")),
            ("Multi", cerun.REG_MULTI_SZ, "one\0two\0\0".encode("utf-16-le")),
            ("Odd", cerun.REG_SZ, b"abc"),
            ("Short", cerun.REG_DWORD, b"\x01\x02"),
            ("Blob", 3, bytes(600)),
            ("Huge", 3, bytes(5000)),
            ("N" * 300, cerun.REG_DWORD, bytes(4)),
            ("Accent", cerun.REG_SZ, cerun.sz("é€")),
        ],
        keys={"Deep": nested(34)},
    ),
    cerun.HKEY_CURRENT_USER: cerun.Key(),
}


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
def test_probe_runs_every_step_and_dumps_the_registry(built):
    data = sectors(8, wrong={5}) + b"tail"  # the tail is not a whole sector: left out
    report = cerun.run(
        built / "mips" / "probe.exe",
        [(cerun.WM_LBUTTONDOWN, 1, 0)],
        "\\MD\\probe.exe",
        {"\\MD\\probe.dat": data},
        PROBE_REGISTRY,
    )
    assert report.exit_code == 0
    log = [line.split(" ", 1)[1] for line in report.files["\\MD\\probe.log"].decode().splitlines()]
    modes = ("buffered", "unbuffered")
    reads = [f"read {mode} pass {n}: 4096 bytes in 16 ms, 1 sectors wrong" for mode in modes for n in (1, 2)]
    assert log[:6] == [
        "probe start",
        "1/5 system",
        "os 6.0 build 0 platform 3",
        "memory load 40, physical 18432 of 30720 KB free, virtual 31744 of 32768 KB free",
        "screen 800x480, 16 bits per pixel",
        "2/5 folders",
    ]
    assert log[6:9] == ["  MD attributes 10 size 0", "list \\*: 1 entries", "  probe.dat attributes 80 size 4100"]
    assert log[9].startswith("  probe.log attributes 80 size ")
    assert log[10] == "list \\MD\\*: 2 entries"
    assert log[11] == "3/5 registry"
    assert log[12].startswith("registry: 34 keys, 7 values, 2 errors, ")
    assert log[12].endswith(" ms, truncated 0, write failed 0")
    assert log[13:] == [
        "4/5 reads",
        reads[0],
        reads[1],
        "sector buffered: 100 reads of sector 0 in 16 ms, 0 wrong",
        reads[2],
        reads[3],
        "sector unbuffered: 100 reads of sector 0 in 16 ms, 0 wrong",
        "5/5 drawing",
        "draw direct: 30 frames of 12 texts in 16 ms",
        "draw back buffer: 30 frames of 12 texts in 16 ms",
        "Done, files closed. Tap to close.",
        "tap",
        "exit",
    ]
    assert report.texts.count("11: 1084") == 2  # last frame, last row, both drawing passes
    text = report.files["\\MD\\registry.txt"].decode()
    assert '"Path"=sz:"C:\\\\a \\"b\\""\r\n' in text
    assert '"Expand"=expand_sz:"%x%"\r\n"Multi"=multi_sz:"one","two"\r\n' in text
    assert '"Odd"=hex(1):61,62,63\r\n"Short"=hex(4):01,02\r\n' in text
    assert '"Blob"=hex(3):' + ",".join(["00"] * 512) + ",... ; 600 bytes\r\n" in text
    assert "; value 6: error 234\r\n; value 7: error 234\r\n" in text
    assert '"Accent"=sz:"é€"\r\n' in text
    assert "[HKEY_LOCAL_MACHINE\\Deep\\L0\\L1" in text
    assert "; depth limit, subkeys not listed\r\n" in text
    assert '"Leaf"' not in text
    assert text.endswith("[HKEY_CURRENT_USER]\r\n")


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
def test_probe_without_its_data_file_skips_the_read_timings(built):
    report = cerun.run(built / "mips" / "probe.exe", [(cerun.WM_TIMER, 1, 0)], "\\MD\\probe.exe")
    log = [line.split(" ", 1)[1] for line in report.files["\\MD\\probe.log"].decode().splitlines()]
    assert "probe.dat: error 2, read timings skipped" in log
    assert log[-2:] == ["timeout", "exit"]
    assert "registry: 7 keys, 8 values, 0 errors" in " ".join(log)


@pytest.mark.skipif(not shutil.which("clang-20"), reason="clang-20 missing")
def test_buffered_output_drops_the_rest_after_a_failed_write_and_stops_at_its_limit(tmp_path):
    # out.c built for the host with AddressSanitizer: a write past its buffer aborts the program.
    program = tmp_path / "out_test"
    sources = [
        Path(__file__).parent / "medianav_host" / "out_test.c",
        MEDIANAV / "src" / "out.c",
        MEDIANAV / "src" / "log.c",
    ]
    flags = ["-fshort-wchar", "-fsanitize=address", "-g", "-Wall", "-Wextra", "-Werror"]
    includes = [f"-I{MEDIANAV / 'include'}", f"-I{MEDIANAV / 'src'}"]
    subprocess.run(["clang-20", *flags, *includes, *map(str, sources), "-o", str(program)], check=True)
    result = subprocess.run([str(program)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines() == [
        "failed 1 truncated 0 written 8192 accepted 8192 writes 2",
        "failed 0 truncated 1 written 20000 accepted 20000 writes 3",
    ]


def test_model_folders_space_mutex_and_early_messages():
    gdb, ce = fake_ce({"\\MD\\dump\\x": b"1"})
    with pytest.raises(cerun.RunError, match="outside the program's folder"):
        ce.CreateDirectoryW([put_wide(gdb, 0x100, "\\Storage Card\\new"), 0])
    assert ce.CreateDirectoryW([put_wide(gdb, 0x100, "\\MD\\dump"), 0]) == 0  # holds an input file
    assert ce.GetLastError([]) == cerun.ERROR_ALREADY_EXISTS
    assert ce.CreateDirectoryW([put_wide(gdb, 0x100, "\\MD\\new"), 0]) == 1
    assert ce.CreateDirectoryW([put_wide(gdb, 0x100, "\\MD\\new"), 0]) == 0
    assert ce.FindFirstFileW([put_wide(gdb, 0x100, "\\MD\\new\\*"), 0x300]) == 0xFFFFFFFF  # empty folder
    assert ce.FindFirstFileW([put_wide(gdb, 0x100, "\\MD\\*"), 0x300]) > 0
    assert ce.GetDiskFreeSpaceExW([0, 0x400, 0, 0x410]) == 1
    assert struct.unpack_from("<QQQ", gdb.memory, 0x400) == (cerun.DISK_FREE, 0, cerun.DISK_FREE)
    ce.SetLastError([5])
    assert ce.CreateMutexW([0, 0, 0]) > 0
    assert ce.GetLastError([]) == 5  # a new mutex leaves the last error alone
    ce.conditions.mutex_taken = True
    ce.CreateMutexW([0, 0, 0])
    assert ce.GetLastError([]) == cerun.ERROR_ALREADY_EXISTS
    ce.conditions.early.append((cerun.WM_LBUTTONDOWN, 1, 0))
    assert ce.PeekMessageW([0x500, 0, 0, 0, 1]) == 0  # no window yet
    ce.windows[0x40] = cerun.Window(0x40, 0x1000, "w")
    assert ce.PeekMessageW([0x500, 0, 0, 0, 1]) == 1
    assert struct.unpack_from("<II", gdb.memory, 0x500) == (0x40, cerun.WM_LBUTTONDOWN)
    assert ce.PeekMessageW([0x500, 0, 0, 0, 1]) == 0
    ce.quit = True
    assert ce.PeekMessageW([0x500, 0, 0, 0, 1]) == 1
    assert struct.unpack_from("<II", gdb.memory, 0x500) == (0x40, cerun.WM_QUIT)


def test_model_existing_files_and_attributes():
    gdb, ce = fake_ce({"\\MD\\a.log": b"x", "\\MD\\d\\f": b"y"})
    for disposition in (2, 4):
        ce.SetLastError([7])
        assert ce.CreateFileW([put_wide(gdb, 0x100, "\\MD\\a.log"), cerun.GENERIC_WRITE, 0, 0, disposition, 0x80, 0])
        assert ce.GetLastError([]) == cerun.ERROR_ALREADY_EXISTS
    assert ce.report.files["\\MD\\a.log"] == b""  # CREATE_ALWAYS emptied it, OPEN_ALWAYS kept that
    assert ce.CreateFileW([put_wide(gdb, 0x100, "\\MD\\new.log"), cerun.GENERIC_WRITE, 0, 0, 4, 0x80, 0])
    assert ce.GetLastError([]) == 0
    assert ce.CreateDirectoryW([put_wide(gdb, 0x100, "\\MD\\a.log"), 0]) == 0
    assert ce.GetFileAttributesW([put_wide(gdb, 0x100, "\\MD\\a.log")]) == cerun.FILE_ATTRIBUTE_NORMAL
    assert ce.GetFileAttributesW([put_wide(gdb, 0x100, "\\MD\\d")]) == cerun.FILE_ATTRIBUTE_DIRECTORY
    assert ce.CreateDirectoryW([put_wide(gdb, 0x100, "\\MD\\e"), 0]) == 1
    assert ce.GetFileAttributesW([put_wide(gdb, 0x100, "\\MD\\e")]) == cerun.FILE_ATTRIBUTE_DIRECTORY
    assert ce.GetFileAttributesW([put_wide(gdb, 0x100, "\\MD\\none")]) == 0xFFFFFFFF
    assert ce.GetLastError([]) == cerun.ERROR_FILE_NOT_FOUND


def test_model_locked_huge_files_and_full_disk():
    conditions = cerun.Conditions(huge={"\\Big\\movie"}, locked={"\\Windows\\held"}, write_limit=("\\MD\\k", 6))
    gdb = MemGdb()
    inputs = {"\\Big\\movie": b"abc", "\\Windows\\held": b"x"}
    ce = cerun.FakeCE(gdb, [], "\\MD\\dump.exe", inputs, None, conditions)
    assert ce.CreateFileW([put_wide(gdb, 0x100, "\\Windows\\held"), cerun.GENERIC_READ, 3, 0, 3, 0x80, 0]) == 0xFFFFFFFF
    assert ce.GetLastError([]) == cerun.ERROR_SHARING_VIOLATION
    ce.FindFirstFileW([put_wide(gdb, 0x100, "\\Big\\*"), 0x300])
    assert struct.unpack_from("<II", gdb.memory, 0x300 + 28) == (1, 3)  # size high, size low
    out = ce.CreateFileW([put_wide(gdb, 0x100, "\\MD\\k\\o"), cerun.GENERIC_WRITE, 0, 0, 2, 0x80, 0])
    other = ce.CreateFileW([put_wide(gdb, 0x100, "\\MD\\log"), cerun.GENERIC_WRITE, 0, 0, 2, 0x80, 0])
    gdb.write(0x600, b"12345678")
    assert ce.WriteFile([out, 0x600, 4, 0, 0]) == 1
    assert ce.WriteFile([out, 0x600, 4, 0, 0]) == 0
    assert ce.GetLastError([]) == cerun.ERROR_DISK_FULL
    assert ce.WriteFile([other, 0x600, 8, 0, 0]) == 1  # outside the full folder
    assert ce.report.files["\\MD\\k\\o"] == b"1234"


def dump_log(report, name="\\MD\\ULC2_recovery.log"):
    return [line.split(" ", 1)[1] for line in report.files[name].decode().splitlines()]


# A unit as the dump sees it: the key in \MD, two volumes, a held file, a file of 4 GiB or more, the root's files.
UNIT = {
    "\\MD\\ULC2_recovery.exe": b"MZ",
    "\\MD\\cecmd.exe": b"MZ",
    "\\debugfile_1.log": b"boot log\r\n",
    "\\Storage Card\\big.bin": bytes(range(256)) * 300,  # 76 800 bytes: two 64 KB reads
    "\\Storage Card\\Img\\a.png": b"png",
    "\\Storage Card2\\x.dat": b"tiny",
    "\\Storage Card2\\movie.mkv": b"m",
    "\\Windows\\held.dll": b"held!",
}
COPIES = "\\MD\\dump\\files"


def run_dump(built, script, inputs=None, **conditions):
    return cerun.run(
        built / "mips" / "dump.exe",
        script,
        "\\MD\\ULC2_recovery.exe",
        UNIT if inputs is None else inputs,
        PROBE_REGISTRY,
        cerun.Conditions(**conditions),
    )


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
def test_dump_copies_everything_outside_the_key_smallest_folder_first(built):
    report = run_dump(
        built, [(cerun.WM_TIMER, 1, 0)], huge={"\\Storage Card2\\movie.mkv"}, locked={"\\Windows\\held.dll"}
    )
    assert report.exit_code == 0
    files = report.files
    assert files[COPIES + "\\debugfile_1.log"] == UNIT["\\debugfile_1.log"]
    assert files[COPIES + "\\Storage Card\\big.bin"] == UNIT["\\Storage Card\\big.bin"]
    assert files[COPIES + "\\Storage Card\\Img\\a.png"] == b"png"
    assert files[COPIES + "\\Storage Card2\\x.dat"] == b"tiny"
    assert not any(path.startswith(COPIES + "\\MD") for path in files)
    assert COPIES + "\\Storage Card2\\movie.mkv" not in files
    assert COPIES + "\\Windows\\held.dll" not in files
    assert COPIES + "\\Windows" in report.folders
    log = dump_log(report)
    assert log[:3] == ["dump start", "1/4 system", "os 6.0 build 0"]
    assert "2/4 registry" in log and "3/4 inventory" in log and "4/4 copy" in log
    assert any(line.startswith("registry: 34 keys, 7 values, 2 errors, ") for line in log)
    assert "top (root files): 1 files, 0 MB" in log
    assert "top Storage Card2: 2 files, 0 MB" in log
    assert "inventory: 6 files, 0 MB" in " ".join(log)
    assert "space Storage Card: 3072 MB free of 7168 MB" in log
    assert "space (key): 3072 MB free of 7168 MB" in log
    copies = [line for line in log if line.startswith("copy ")]
    assert copies[:3] == ["copy Storage Card2", "copy Windows", "copy Storage Card"]  # by size, not listing order
    assert "open error 32: \\Windows\\held.dll" in log
    assert "4 GiB or more, skipped error 0: \\Storage Card2\\movie.mkv" in log
    assert "copy: 4 copied, 0 kept, 2 failed, 0 of 0 MB" in log
    assert log[-3:] == ["Done: 4 copied, 0 kept, 2 failed", "timeout", "exit"]
    inventory = files["\\MD\\dump\\inventory.txt"].decode()
    assert "00000010\t0\t\\Storage Card\r\n" in inventory
    assert "00000080\t76800\t\\Storage Card\\big.bin\r\n" in inventory
    assert "00000080\t1:1\t\\Storage Card2\\movie.mkv\r\n" in inventory
    assert "\\MD" not in inventory
    assert files["\\MD\\dump\\registry.txt"].startswith(b"; dCipher")
    assert "dCipher dump" in report.texts


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
def test_dump_keeps_copies_of_the_right_size_and_redoes_the_others(built):
    inputs = {
        **UNIT,
        "\\MD\\ULC2_recovery.log": b"1000 dump start\r\n",  # an earlier run: the program starts again all the same
        COPIES + "\\debugfile_1.log": b"0123456789",  # same size: kept
        COPIES + "\\Storage Card2\\x.dat": b"ti",  # cut copy: done again
    }
    report = run_dump(built, [(cerun.WM_LBUTTONDOWN, 1, 0)], inputs)
    assert COPIES + "\\debugfile_1.log" not in report.files
    assert report.files[COPIES + "\\Storage Card2\\x.dat"] == b"tiny"
    log = dump_log(report)
    assert log[0] == "dump start" and log[1] == "dump start"
    assert "copy: 5 copied, 1 kept, 0 failed, 0 of 0 MB" in log
    assert not any(line.startswith("folder error") for line in log)
    assert log[-2:] == ["tap", "exit"]


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
def test_dump_stops_on_a_tap_with_its_files_closed(built):
    report = run_dump(built, [(cerun.WM_TIMER, 1, 0)], early=[(cerun.WM_LBUTTONDOWN, 1, 0)])
    log = dump_log(report)
    assert "tap: stop requested" in log
    assert "copy: 0 copied, 0 kept, 0 failed, 0 of 0 MB, stopped" in log
    assert "Stopped: 0 copied, 0 kept, 0 failed" in log
    assert report.files[COPIES + "\\debugfile_1.log"] == b""  # opened, then left at once: done again next time
    assert not any(path.startswith(COPIES + "\\Storage") for path in report.files)


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
def test_dump_stops_when_the_key_is_full(built):
    report = run_dump(built, [(cerun.WM_TIMER, 1, 0)], write_limit=(COPIES, 1000))
    log = dump_log(report)
    assert "write error 112 at 0, copy stopped: \\MD\\dump\\files\\Storage Card\\big.bin" in log
    assert any(line.startswith("copy: ") and line.endswith(", stopped") for line in log)


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
def test_dump_started_twice_leaves_at_once(built):
    report = run_dump(built, [], mutex_taken=True)
    assert report.exit_code == 0
    assert dump_log(report) == ["dump start", "already running, exit"]
    assert "RegisterClassW" not in report.calls


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
def test_dump_names_too_long_and_deep_trees_are_logged_not_cut(built):
    deep = "\\Deep" + "\\d" * 30 + "\\leaf"
    long_name = "\\Storage Card\\" + "n" * 250
    inputs = {"\\MD\\ULC2_recovery.exe": b"MZ", deep: b"x", long_name: b"y", "\\Storage Card\\" + "m" * 240: b"z"}
    report = run_dump(built, [(cerun.WM_TIMER, 1, 0)], inputs)
    log = dump_log(report)
    assert any(line.startswith("depth limit, not listed error 0: \\Deep\\d") for line in log)
    assert any(line.startswith("path too long, skipped error 0: nnnn") for line in log)
    assert any(line.startswith("copy path too long, skipped error 0: \\Storage Card\\mmmm") for line in log)
    assert not any("leaf" in path or "nnnn" in path for path in report.files)


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
def test_dump_stops_when_its_window_is_closed_during_the_copy(built):
    report = run_dump(built, [], early=[(cerun.WM_TIMER, 1, 0)])  # closes the window, as anything else could
    log = dump_log(report)
    assert log[-5:] == [
        "timeout",
        "window closed, copy stopped",
        "copy: 0 copied, 0 kept, 0 failed, 0 of 0 MB, stopped",
        "Stopped: 0 copied, 0 kept, 0 failed",
        "exit",
    ]
    assert "GetMessageW" not in report.calls
    assert report.exit_code == 0


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
def test_dump_reports_a_copy_folder_it_cannot_make(built):
    report = run_dump(built, [(cerun.WM_TIMER, 1, 0)], {**UNIT, COPIES: b"a file in the way"})
    log = dump_log(report)
    assert "folder error 183: \\MD\\dump\\files" in log
    assert not any(line.startswith("copy: ") for line in log)
    assert log[-3:] == ["Done: 0 copied, 0 kept, 0 failed", "timeout", "exit"]


# Window probe. The other programs' windows, as the scenes give them to the emulated unit.
HOME = cerun.Foreign(0x7C0A0010, "CGUIEmptyDlg 0018F2A0", "Home", extended=0x04000000)
RADIO = cerun.Foreign(
    0x7C0A0020,
    "RadioDlg",
    "Radio",
    children=[cerun.Foreign(0x7C0A0021 + i, "Button", f"P{i}", (80 * i, 400, 80 * i + 70, 470)) for i in range(10)],
)
BLUETOOTH = cerun.Foreign(0x7C0A0040, "AppBt", "AppBt", (0, 0, 0, 0), 0x03B00002, visible=False, style=0)
TIMER = (cerun.WM_TIMER, 1, 0)
WINPROBE_STAGES = ["\\MD\\winprobe-pixels.stage", "\\MD\\winprobe-capture.stage"]


def tap(x, y=30):
    return (cerun.WM_LBUTTONDOWN, 1, (y << 16) | x)


def scenes():
    """Home; then the same windows with another picture; then the radio screen in front."""
    return [
        cerun.Scene([HOME, BLUETOOTH], HOME.handle, 0x00102030, turns=4),
        cerun.Scene([HOME, BLUETOOTH], HOME.handle, 0x00405060, turns=4),
        cerun.Scene([RADIO, HOME, BLUETOOTH], RADIO.handle, 0x00405060),
    ]


def own_window(log, name):
    """Handle of the probe's banner or panel, from the line that announces it."""
    return int(next(line for line in log if line.startswith(f"{name} 0x")).split()[1].rstrip(":"), 16)


def run_winprobe(build, script, inputs=None, **conditions):
    conditions.setdefault("scenes", scenes())
    report = cerun.run(
        build / "mips" / "winprobe.exe", script, "\\MD\\ULC2_recovery.exe", inputs, None, cerun.Conditions(**conditions)
    )
    return report, dump_log(report, "\\MD\\winprobe.log")


@pytest.fixture(scope="module")
def built_short(tmp_path_factory):
    """The programs with a window probe that stops after 30 ticks and closes its panel after 4."""
    if not TOOLS:
        pytest.skip("clang-20, lld-link-20 or llvm-dlltool-20 missing")
    build = tmp_path_factory.mktemp("medianav-short")
    options = ["-s", "-C", str(MEDIANAV), f"BUILD={build}", "DEFINES=-DRUN_TICKS=30 -DPANEL_TICKS=4", "mips"]
    subprocess.run(["make", *options], check=True, capture_output=True)
    return build


def test_winprobe_imports_nothing_that_sends_a_message_or_an_input(built):
    imports = set(cerun.load_pe((built / "mips" / "winprobe.exe").read_bytes()).imports.values())
    assert {"EnumWindows", "GetForegroundWindow", "GetClassNameW", "GetPixel", "CreateDIBSection"} <= imports
    # Nor one that reads a window title.
    assert not [name for name in imports if name.startswith(("GetWindowText", "InternalGetWindowText"))]
    senders = ("PostMessage", "SendMessage", "SendNotifyMessage", "PostThreadMessage", "BroadcastSystemMessage")
    inputs = ("keybd_event", "mouse_event", "SendInput", "PostKeybdMessage", "SetWindowLong", "MoveWindow")
    assert not [name for name in imports if name.startswith(senders + inputs)]


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
def test_winprobe_lists_the_windows_and_captures_the_screen(built):
    script = [TIMER] * 10 + [tap(200), tap(400), TIMER]
    script += [(0x0006, 1, 0), (0xC123, 5, 6), (0x0100, 0x25, 0), (0x0005, 0, 0)]  # the last one is not logged
    script += [TIMER] * 8 + [tap(700)]
    report, log = run_winprobe(built, script, {"\\MD\\winprobe\\shot-001.bmp": b"earlier run"})
    assert report.exit_code == 0
    assert log[:9] == [
        "winprobe start",
        "screen 800x480",
        "find: AppMain, NAVI",
        "FindWindowW AppMain 0x00000000, NAVI 0x00000000",
        "enumerate: handles, classes, rectangles",
        "snapshot 1: 2 top-level windows, 2 listed, foreground 0x7c0a0010",
        '  0x7c0a0010 process 0x04a00002 "CGUIEmptyDlg 0018F2A0" at 0,0 size 800x480 style 90000000'
        " extended 04000000 visible foreground",
        '  0x7c0a0040 process 0x03b00002 "AppBt" at 0,0 size 0x0 style 00000000 extended 00000000',
        "banner: creating, topmost, not activated",
    ]
    # Shown without activation: the foreground stays where it was.
    banner = own_window(log, "banner")
    assert log[9] == f"banner 0x{banner:08x}: style 90000000, extended 08000008, foreground 0x7c0a0010"
    assert log[10:12] == ["pixels: GetPixel on the screen", "pixels: 24 points, 24 read, in 16 ms, last 0x00102030"]
    # Tick 2: the banner heads the Z order.
    assert log[12:16] == [
        "snapshot 2: 3 top-level windows, 3 listed, foreground 0x7c0a0010",
        f'  0x{banner:08x} process 0x05e00002 "dCipherWinProbe" at 0,0 size 800x60'
        " style 90000000 extended 08000008 visible banner",
        '  0x7c0a0010 process 0x04a00002 "CGUIEmptyDlg 0018F2A0" at 0,0 size 800x480 style 90000000'
        " extended 04000000 visible foreground",
        '  0x7c0a0040 process 0x03b00002 "AppBt" at 0,0 size 0x0 style 00000000 extended 00000000',
    ]
    # Tick 4: the picture alone changes. The first capture waits for two quiet ticks, and is numbered after the
    # one already on the key, which is left as it is.
    assert log[16:18] == [
        "capture: screen to bitmap",
        "shot winprobe\\shot-002.bmp: blit 16 ms, write 16 ms, after snapshot 2, foreground 0x7c0a0010"
        ' "CGUIEmptyDlg 0018F2A0"',
    ]
    shot = report.files["\\MD\\winprobe\\shot-002.bmp"]
    assert len(shot) == 14 + 52 + 800 * 480 * 2
    assert struct.unpack_from("<2sIHHI", shot) == (b"BM", len(shot), 0, 0, 66)
    assert struct.unpack_from("<IiiHHII", shot, 14) == (40, 800, 480, 1, 16, 3, 768000)
    assert struct.unpack_from("<3I", shot, 54) == (0xF800, 0x07E0, 0x001F)
    assert set(struct.unpack_from("<384000H", shot, 66)) == {0x60 >> 3 << 11 | 0x50 >> 2 << 5 | 0x40 >> 3}
    # Tick 8: the radio screen in front, its 10 children counted and the first 8 listed.
    assert log[18:22] == [
        "snapshot 3: 4 top-level windows, 12 listed, foreground 0x7c0a0020",
        log[13],
        '  0x7c0a0020 process 0x04a00002 "RadioDlg" at 0,0 size 800x480 style 90000000'
        " extended 00000000 visible foreground",
        "    10 children",
    ]
    assert log[22] == (
        '    child 0x7c0a0021 process 0x04a00002 "Button" at 0,400 size 70x70 style 90000000 extended 00000000 visible'
    )
    assert [line.split()[1] for line in log[22:30]] == [f"0x{0x7C0A0021 + i:08x}" for i in range(8)]
    assert log[30].startswith('  0x7c0a0010 process 0x04a00002 "CGUIEmptyDlg 0018F2A0" at ')
    assert not log[30].endswith("foreground")
    # Taps: MOVE puts the banner at the bottom, the middle of the banner does nothing.
    assert log[32:36] == [
        "tap banner 200,30 zone MOVE",
        "banner moved to the bottom",
        "tap banner 400,30 zone none",
        "snapshot 4: 4 top-level windows, 12 listed, foreground 0x7c0a0020",
    ]
    assert " at 0,420 size 800x60 " in log[36]
    # Messages received: activation, a registered message, a key; the others are not logged.
    assert [line for line in log if line.startswith("message ")] == [
        f"message 0x0006 to 0x{banner:08x}, wparam 0x00000001, lparam 0x00000000",
        f"message 0xc123 to 0x{banner:08x}, wparam 0x00000005, lparam 0x00000006",
        f"message 0x0100 to 0x{banner:08x}, wparam 0x00000025, lparam 0x00000000",
    ]
    # The radio screen and the move wait for the eight ticks between two captures: one capture for both.
    assert log[-4:] == [
        'shot winprobe\\shot-003.bmp: blit 16 ms, write 16 ms, after snapshot 4, foreground 0x7c0a0020 "RadioDlg"',
        "tap banner 700,30 zone CLOSE",
        "close tapped",
        "exit: 19 ticks, 4 snapshots, 2 shots, 3 messages",
    ]
    # Every stage marker written was removed, and nothing else was deleted or left behind.
    assert sorted(report.deleted) == sorted(WINPROBE_STAGES)
    assert sorted(report.files) == [
        "\\MD\\winprobe.log",
        "\\MD\\winprobe\\shot-002.bmp",
        "\\MD\\winprobe\\shot-003.bmp",
    ]
    assert {"FULL", "MOVE", "CLOSE", "front: RadioDlg", "4 win  4 snap  2 shot  29:56 left"} <= set(report.texts)
    assert "GetWindowTextW" not in report.calls
    assert report.calls.count("GetClassNameW") == 2 + 3 * 7 + 12 * 12


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
def test_winprobe_never_reads_a_title(built):
    renamed = cerun.Foreign(HOME.handle, HOME.class_name, "Menu", extended=HOME.extended)
    two = [cerun.Scene([HOME], HOME.handle, turns=3), cerun.Scene([renamed], HOME.handle)]
    report, log = run_winprobe(built, [TIMER] * 22 + [tap(700)], scenes=two)
    assert report.exit_code == 0
    # A window renamed at tick 3 is not a change: titles are neither read nor logged.
    assert "alive: tick 20, foreground 0x7c0a0010, 2 windows, 2 snapshots, 1 shots, slowest tick 128 ms" in log
    assert not [line for line in log if "Home" in line or "Menu" in line]
    assert "GetWindowTextW" not in report.calls


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
@pytest.mark.parametrize("refused", [False, True])
def test_winprobe_panel_takes_the_foreground_and_gives_it_back(built_short, refused):
    script = [TIMER] * 3 + [tap(10), TIMER, TIMER, tap(400, 240), TIMER, TIMER, tap(10), *[TIMER] * 6, tap(700)]
    report, log = run_winprobe(built_short, script, scenes=scenes()[:1], foreground_refused=refused)
    assert report.exit_code == 0
    banner, panel = own_window(log, "banner"), own_window(log, "panel")
    opened = log.index("tap banner 10,30 zone FULL")
    assert log[opened + 1 : opened + 4] == [
        "panel: hiding the banner",
        "panel: creating, full screen",
        # A visible window created without WS_EX_NOACTIVATE has the foreground, whatever SetForegroundWindow says.
        f"panel 0x{panel:08x}: SetForegroundWindow {int(not refused)}, foreground 0x{panel:08x}",
    ]
    listed = log.index(f"snapshot 3: 4 top-level windows, 4 listed, foreground 0x{panel:08x}")
    assert log[listed + 1 : listed + 3] == [
        f'  0x{banner:08x} process 0x05e00002 "dCipherWinProbe" at 0,0 size 800x60'
        " style 80000000 extended 08000008 banner",
        f'  0x{panel:08x} process 0x05e00002 "dCipherWinProbePanel" at 0,0 size 800x480'
        " style 90000000 extended 00000000 visible foreground panel",
    ]
    # A tap closes the panel: the foreground goes back by itself, the banner is shown again without activation.
    closed = log.index("tap panel 400,240")
    assert log[closed + 1 : closed + 3] == [
        "panel: closed, showing the banner",
        "foreground after the panel: 0x7c0a0010",
    ]
    # Opened again and left alone, the panel closes after its 4 ticks. No capture while it is open.
    again = log.index("panel: time limit")
    assert log[again + 1 : again + 3] == ["panel: closed, showing the banner", "foreground after the panel: 0x7c0a0010"]
    assert [line[:4] for line in log[again + 3 :]] == ["snap", *["  0x"] * 3, "capt", "shot", "tap ", "clos", "exit"]
    assert log[-1] == "exit: 13 ticks, 6 snapshots, 1 shots, 0 messages"
    assert {"dCipher window probe", "Full screen. Tap to go back (1 s)", "Full screen. Tap to go back (0 s)"} <= set(
        report.texts
    )
    # The program showed, hid and destroyed its own windows only: the emulated unit refuses any other handle.
    assert report.calls.count("DestroyWindow") == 3


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
def test_winprobe_stops_by_itself_with_its_panel_open(built_short):
    report, log = run_winprobe(built_short, [TIMER] * 28 + [tap(10), TIMER, TIMER], scenes=scenes()[:1])
    assert report.exit_code == 0
    assert log[-2:] == ["time limit", "exit: 30 ticks, 3 snapshots, 1 shots, 0 messages"]
    assert report.calls.count("DestroyWindow") == 2
    assert "3 win  2 snap  1 shot  0:00 left" in report.texts


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
@pytest.mark.parametrize(("answers", "reason", "ticks"), [(1, "key gone", 20), (0, "time limit", 30)])
def test_winprobe_leaves_when_the_key_is_pulled_out(built_short, answers, reason, ticks):
    # The program's file answers at start, then no more: the probe leaves at the next "alive" tick. A file that
    # never answered tells nothing, and the probe runs to its time limit.
    report, log = run_winprobe(built_short, [TIMER] * 30, key_pulled_after=answers)
    assert report.exit_code == 0
    assert log[-2] == reason
    assert log[-1].startswith(f"exit: {ticks} ticks, ")
    assert ("the program's file does not answer: the removal of the key will not be seen" in log) == (not answers)
    assert report.calls.count("DestroyWindow") == 1


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
def test_winprobe_skips_the_stages_an_earlier_run_stopped_in(built):
    markers = dict.fromkeys(WINPROBE_STAGES, b"")
    report, log = run_winprobe(built, [TIMER] * 12 + [tap(700)], markers)
    assert report.exit_code == 0
    for stage in ("pixels", "capture"):
        assert f"winprobe-{stage}.stage found: an earlier run stopped in this stage, skipped" in log
    assert not {"GetWindowTextW", "GetPixel", "CreateDIBSection", "BitBlt", "DeleteFileW"} & set(report.calls)
    # The markers stay for the next run; windows are still listed.
    assert sorted(report.files) == ["\\MD\\winprobe.log"]
    assert any(line.startswith('  0x7c0a0020 process 0x04a00002 "RadioDlg" at 0,0 ') for line in log)
    assert log[-1] == "exit: 12 ticks, 3 snapshots, 0 shots, 0 messages"


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
@pytest.mark.parametrize(
    ("conditions", "lines", "shots"),
    [
        ({"no_pixels": True}, ["pixels: 24 points, 0 read, in 16 ms, last 0xffffffff", "pixels: none read, off"], 2),
        ({"no_dib": True}, ["capture: no bitmap, error 8, off"], 0),
        ({"blit_fails": True}, ["capture: BitBlt failed, error 87, off"], 0),
        ({"locked": {"\\MD\\winprobe\\shot-001.bmp"}}, ["capture: file not created, error 32, off"], 0),
        ({"write_limit": ("\\MD\\winprobe", 100000)}, ["capture: write failed, error 112, off"], 0),
    ],
)
def test_winprobe_goes_on_without_what_fails(built, conditions, lines, shots):
    report, log = run_winprobe(built, [TIMER] * 22 + [tap(700)], **conditions)
    assert report.exit_code == 0
    for line in lines:
        assert line in log
    # The windows are listed to the end, and a failed stage does not leave its marker behind.
    assert "snapshot 3: 4 top-level windows, 12 listed, foreground 0x7c0a0020" in log
    assert log[-1] == f"exit: 22 ticks, 3 snapshots, {shots} shots, 0 messages"
    assert not [path for path in report.files if path.endswith(".stage")]
    assert sum(path.endswith(".bmp") for path in report.files) == shots  # no cut image left behind
    assert sum(line.startswith("capture: ") for line in log) == (1 if shots else 2)


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
def test_winprobe_started_twice_leaves_at_once(built):
    report, log = run_winprobe(built, [], mutex_taken=True)
    assert report.exit_code == 0
    assert log == ["winprobe start", "already running, exit"]
    assert not {"EnumWindows", "CreateWindowExW"} & set(report.calls)


@pytest.mark.skipif(not QEMU, reason="qemu-system-mipsel missing")
def test_winprobe_keeps_to_its_limits_on_a_crowded_screen(built):
    def window(i):
        children = [cerun.Foreign(0x7D000000 + 256 * i + c, "Child", f"c{c}") for c in range(1, 10)]
        return cerun.Foreign(
            0x7D000000 + 256 * i, f"Class{i:02d}" + "x" * 40, f"Title{i:02d}" + "y" * 40, children=children
        )

    crowd = [window(i) for i in range(60)]
    report, log = run_winprobe(
        built, [TIMER, TIMER, tap(700)], scenes=[cerun.Scene(crowd, crowd[5].handle, 0x00FFFFFF)]
    )
    assert report.exit_code == 0
    # 48 top-level windows are kept; their children are listed while room is left for the windows that follow.
    assert log[5] == "snapshot 1: 48 top-level windows, 256 listed, foreground 0x7d000500"
    first = log[6 : log.index("banner: creating, topmost, not activated")]
    tops = [line for line in first if not line.startswith("    ")]
    assert [line.split()[0] for line in tops] == [f"0x{0x7D000000 + 256 * i:08x}" for i in range(48)]
    assert sum(line.startswith("    child ") for line in first) == 256 - 48
    assert sum(line == "    9 children" for line in first) == 48  # counted even where they are not listed
    assert (first[2].split()[1], first[-1]) == ("0x7d000001", "    9 children")
    assert f'"Class00{"x" * 32}" at ' in tops[0]  # names cut to 39 characters
    assert tops[5].endswith(" visible foreground")
    # With the banner, the last top-level window drops out of the 48.
    second = log.index("snapshot 2: 48 top-level windows, 256 listed, foreground 0x7d000500")
    assert f'"Class00{"x" * 32}" at ' in log[second + 2]
    assert not any("0x7d002f00" in line for line in log[second:])
    assert log[-1] == "exit: 2 ticks, 2 snapshots, 0 shots, 0 messages"


def window_ce(scenes=None, **conditions):
    gdb = MemGdb()
    ce = cerun.FakeCE(
        gdb, [TIMER, tap(5)], "\\MD\\p.exe", conditions=cerun.Conditions(scenes=scenes or [], **conditions)
    )
    put_wide(gdb, 0x100, "Mine")
    gdb.write(0x200, struct.pack("<10I", 0, 0x4000, 0, 0, 0, 0, 0, 0, 0, 0x100))
    assert ce.RegisterClassW([0x200]) == 0xC001
    return gdb, ce


def create(ce, style=cerun.WS_POPUP | cerun.WS_VISIBLE, extended=0, rect=(0, 0, 800, 60)):
    return ce.CreateWindowExW([extended, 0x100, 0x100, style, *rect, 0, 0, 0, 0])


def test_model_other_programs_windows_are_read_through_the_scenes():
    gdb, ce = window_ce(scenes())
    seen = []
    ce.call_guest = lambda address, args: seen.append((address, *args)) or 1
    assert ce.EnumWindows([0x4444, 7]) == 1
    assert seen == [(0x4444, HOME.handle, 7), (0x4444, BLUETOOTH.handle, 7)]
    ce.call_guest = lambda address, args: seen.append(args[0]) or 0  # the callback stops the enumeration
    ce.EnumWindows([0x4444, 0])
    assert seen[2:] == [HOME.handle]
    # Scenes follow the number of enumerations: the third from the ninth on, and it stays.
    assert ce.GetPixel([1, 400, 240]) == 0x00102030
    ce.enumerations = 5
    assert ce.GetPixel([1, 400, 240]) == 0x00405060
    assert ce.GetForegroundWindow([]) == HOME.handle
    ce.enumerations = 50
    assert ce.GetForegroundWindow([]) == RADIO.handle
    # Class, title (cut to the buffer), rectangle, visibility, process, styles.
    assert ce.GetClassNameW([RADIO.handle, 0x300, 40]) == 8
    assert ce.wide(0x300) == "RadioDlg"
    assert ce.GetWindowTextW([RADIO.handle, 0x300, 4]) == 3
    assert ce.wide(0x300) == "Rad"
    assert ce.GetWindowTextW([RADIO.handle, 0x300, 0]) == 0
    assert ce.GetWindowRect([RADIO.children[1].handle, 0x300]) == 1
    assert struct.unpack("<4i", gdb.read(0x300, 16)) == (80, 400, 150, 470)
    assert (ce.IsWindowVisible([RADIO.handle]), ce.IsWindowVisible([BLUETOOTH.handle])) == (1, 0)
    assert ce.GetWindowThreadProcessId([BLUETOOTH.handle, 0x300]) == 0x03B00006
    assert ce.u32(0x300) == 0x03B00002
    assert ce.GetWindowThreadProcessId([HOME.handle, 0]) == 0x04A00006
    assert ce.GetWindowLongW([HOME.handle, cerun.GWL_STYLE]) == 0x90000000
    assert ce.GetWindowLongW([HOME.handle, cerun.GWL_EXSTYLE]) == 0x04000000
    assert ce.GetWindowLongW([BLUETOOTH.handle, cerun.GWL_STYLE]) == 0
    # Z order and children.
    assert ce.GetWindow([RADIO.handle, cerun.GW_HWNDNEXT]) == HOME.handle
    assert ce.GetWindow([BLUETOOTH.handle, cerun.GW_HWNDNEXT]) == 0
    assert ce.GetWindow([RADIO.handle, cerun.GW_CHILD]) == RADIO.children[0].handle
    assert ce.GetWindow([RADIO.children[0].handle, cerun.GW_HWNDNEXT]) == RADIO.children[1].handle
    assert ce.GetWindow([RADIO.children[9].handle, cerun.GW_HWNDNEXT]) == 0
    assert ce.GetWindow([HOME.handle, cerun.GW_CHILD]) == 0
    put_wide(gdb, 0x400, "AppBt")
    put_wide(gdb, 0x440, "Radio")
    assert ce.FindWindowW([0x400, 0]) == BLUETOOTH.handle
    assert ce.FindWindowW([0, 0x440]) == RADIO.handle
    assert ce.FindWindowW([0x400, 0x440]) == 0
    # A handle that no window has: failure and the error code, for every reader.
    for call, args in [
        (ce.GetWindow, [0x99, cerun.GW_CHILD]),
        (ce.GetClassNameW, [0x99, 0x300, 8]),
        (ce.GetWindowRect, [0x99, 0x300]),
        (ce.GetWindowThreadProcessId, [0x99, 0]),
        (ce.GetWindowLongW, [0x99, cerun.GWL_STYLE]),
        (ce.IsWindowVisible, [0x99]),
    ]:
        ce.last_error = 0
        assert call(args) == 0
        assert ce.last_error == (0 if call == ce.IsWindowVisible else 1400)
    with pytest.raises(cerun.RunError, match="GetWindow command 3"):
        ce.GetWindow([HOME.handle, 3])
    with pytest.raises(cerun.RunError, match="GetWindowLongW index"):
        ce.GetWindowLongW([HOME.handle, 0xFFFFFFFC])


def test_model_only_the_programs_own_windows_can_be_acted_on():
    _gdb, ce = window_ce(scenes()[:1])
    destroyed = []
    ce.call_guest = lambda address, args: destroyed.append(args[:2]) or 0
    for call, args in [
        (ce.ShowWindow, [HOME.handle, cerun.SW_HIDE]),
        (ce.SetForegroundWindow, [HOME.handle]),
        (ce.SetWindowPos, [HOME.handle, 0, 0, 0, 0, 0, 0]),
        (ce.DestroyWindow, [BLUETOOTH.handle]),
        (ce.SetTimer, [HOME.handle, 1, 250, 0]),
    ]:
        with pytest.raises(cerun.RunError, match="which is not a window of the program"):
            call(args)
    assert ce.DestroyWindow([0x99]) == 0  # no such window at all
    # A window created hidden, topmost and not activated: the foreground does not move.
    banner = create(ce, cerun.WS_POPUP, cerun.WS_EX_TOPMOST | cerun.WS_EX_NOACTIVATE)
    assert (ce.IsWindowVisible([banner]), ce.GetForegroundWindow([])) == (0, HOME.handle)
    assert ce.GetWindowLongW([banner, cerun.GWL_STYLE]) == cerun.WS_POPUP
    assert ce.ShowWindow([banner, cerun.SW_SHOWNA]) == 0
    assert ce.ShowWindow([banner, 5]) == 1  # SW_SHOW does not activate a WS_EX_NOACTIVATE window either
    assert (ce.IsWindowVisible([banner]), ce.GetForegroundWindow([])) == (1, HOME.handle)
    assert ce.GetWindowLongW([banner, cerun.GWL_STYLE]) == cerun.WS_POPUP | cerun.WS_VISIBLE
    assert ce.GetWindowLongW([banner, cerun.GWL_EXSTYLE]) == cerun.WS_EX_TOPMOST | cerun.WS_EX_NOACTIVATE
    assert ce.GetWindowThreadProcessId([banner, 0]) == cerun.OWN_PROCESS + 4
    # A visible window takes the foreground when created; hidden, shown without activation: it does not.
    panel = create(ce, rect=(0, 0, 800, 480))
    assert ce.GetForegroundWindow([]) == panel
    assert [w.handle for w in ce.tops()] == [banner, panel, HOME.handle, BLUETOOTH.handle]  # topmost first
    assert ce.GetWindow([banner, cerun.GW_HWNDNEXT]) == panel
    assert ce.GetWindow([panel, cerun.GW_CHILD]) == 0
    assert ce.ShowWindow([panel, cerun.SW_HIDE]) == 1
    assert ce.GetForegroundWindow([]) == HOME.handle
    assert ce.ShowWindow([panel, cerun.SW_SHOWNA]) == 0
    assert ce.GetForegroundWindow([]) == HOME.handle
    assert ce.ShowWindow([panel, 5]) == 1
    assert ce.GetForegroundWindow([]) == panel
    assert ce.SetForegroundWindow([banner]) == 1
    assert ce.GetForegroundWindow([]) == banner
    ce.conditions.foreground_refused = True
    assert ce.SetForegroundWindow([panel]) == 0
    assert ce.GetForegroundWindow([]) == banner
    # Moved without resizing, then resized without moving, then both.
    assert ce.SetWindowPos([banner, 0, 0, 420, 0, 0, cerun.SWP_NOSIZE]) == 1
    assert ce.windows[banner].rect == (0, 420, 800, 480)
    ce.SetWindowPos([banner, 0, 99, 99, 400, 30, cerun.SWP_NOMOVE])
    assert ce.windows[banner].rect == (0, 420, 400, 450)
    ce.SetWindowPos([banner, 0, 0xFFFFFFF6, 5, 100, 20, 0])
    assert ce.windows[banner].rect == (-10, 5, 90, 25)
    # Destroyed: the window procedure gets WM_DESTROY, the foreground goes back to the other program.
    assert ce.DestroyWindow([banner]) == 1
    assert destroyed == [[banner, cerun.WM_DESTROY]]
    assert ce.GetForegroundWindow([]) == HOME.handle
    assert ce.scene().windows == [HOME, BLUETOOTH]
    assert cerun.FakeCE(MemGdb(), [], "\\MD\\p.exe").scene() == cerun.Scene()


def test_libraries_are_found_by_name_and_their_exports_by_lookup():
    gdb = MemGdb()
    libraries = {"libEGL.dll": {"eglGetError": 0x3000, "eglTerminate": lambda ce, args: -1}}
    ce = cerun.FakeCE(gdb, [], "\\MD\\p.exe", conditions=cerun.Conditions(libraries=libraries))
    stubs = []
    ce.add_stub = lambda name: stubs.append(name) or 0x240000 + 8 * len(stubs)
    assert ce.LoadLibraryW([put_wide(gdb, 0x100, "libGLESv2.dll")]) == 0
    assert ce.GetLastError([]) == cerun.ERROR_MOD_NOT_FOUND
    egl = ce.LoadLibraryW([put_wide(gdb, 0x100, "LIBEGL.DLL")])
    assert egl and ce.loaded == {egl: "libEGL.dll"}
    assert ce.GetProcAddressW([egl, put_wide(gdb, 0x200, "eglSwapBuffers")]) == 0
    assert ce.GetLastError([]) == cerun.ERROR_PROC_NOT_FOUND
    assert ce.GetProcAddressW([egl, put_wide(gdb, 0x200, "eglTerminate")]) == 0x240008
    assert stubs == ["libEGL.dll!eglTerminate"]
    # A function's result is a register: negative values wrap to 32 bits.
    assert ce.library_call("libEGL.dll!eglTerminate", [1, 2]) == 0xFFFFFFFF
    assert ce.library_call("libEGL.dll!eglGetError", []) == 0x3000
    assert ce.report.library_calls == [("eglTerminate", [1, 2]), ("eglGetError", [])]
    assert ce.FreeLibrary([egl]) == 1
    with pytest.raises(cerun.RunError, match="not a library the program loaded"):
        ce.FreeLibrary([egl])
    with pytest.raises(cerun.RunError, match="GetProcAddressW on 0x"):
        ce.GetProcAddressW([egl, 0x200])


class BreakpointGdb(MemGdb):
    """MemGdb that accepts every breakpoint, for the stub table of a Machine."""

    def command(self, _packet):
        return "OK"


def test_each_export_gets_one_breakpoint_until_the_table_is_full():
    machine = object.__new__(cerun.Machine)
    machine.gdb, machine.stubs = BreakpointGdb(), {}
    first = machine.add_stub("libEGL.dll!eglGetError")
    assert first == cerun.LIBRARY_STUB_BASE
    assert machine.add_stub("libEGL.dll!eglTerminate") == first + 8
    assert machine.add_stub("libEGL.dll!eglGetError") == first
    for n in range(2, cerun.LIBRARY_STUBS):
        machine.add_stub(f"lib!f{n}")
    with pytest.raises(cerun.RunError, match="too many library exports"):
        machine.add_stub("lib!one_more")


def message(gdb, ce):
    assert ce.GetMessageW([0x500, 0, 0, 0]) == 1
    return struct.unpack("<II", gdb.read(0x500, 8))


def test_model_script_goes_once_to_the_timer_window_and_the_last_visible_one():
    gdb, ce = window_ce()
    put_wide(gdb, 0x180, "Unknown")
    assert ce.CreateWindowExW([0, 0x180, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]) == 0  # class not registered
    banner = create(ce)
    ce.SetTimer([banner, 1, 250, 0])
    panel = create(ce)
    # A paint per window, the last created first; then the script, once: its timer to the window that set one,
    # its tap to the last visible window.
    assert [message(gdb, ce) for _ in range(4)] == [
        (panel, cerun.WM_PAINT),
        (banner, cerun.WM_PAINT),
        (banner, cerun.WM_TIMER),
        (panel, cerun.WM_LBUTTONDOWN),
    ]
    with pytest.raises(cerun.RunError, match="would wait"):
        ce.GetMessageW([0x500, 0, 0, 0])
    # Without a timer window the timer goes where a tap would; with no visible window the message is dropped.
    ce.queue += [(None, cerun.WM_TIMER, 1, 0), (None, cerun.WM_LBUTTONDOWN, 0, 0), (None, cerun.WM_TIMER, 1, 0)]
    ce.DestroyWindow([banner])
    assert message(gdb, ce) == (panel, cerun.WM_TIMER)
    ce.ShowWindow([panel, cerun.SW_HIDE])
    ce.quit = True
    assert ce.GetMessageW([0x500, 0, 0, 0]) == 0
    ce.quit = False
    with pytest.raises(cerun.RunError, match="would wait"):
        ce.GetMessageW([0x500, 0, 0, 0])
    assert ce.queue == []


def test_model_screen_pixels_capture_and_file_deletion():
    gdb, ce = window_ce([cerun.Scene(colour=0x00F80408)])
    assert ce.GetPixel([1, 799, 479]) == 0x00F80408
    assert ce.GetPixel([1, 800, 0]) == cerun.CLR_INVALID
    assert ce.GetPixel([1, 0, 480]) == cerun.CLR_INVALID
    # A 4 x 2 image of 16 bits: BitBlt into the memory DC fills it with the scene's colour as RGB565.
    gdb.write(0x600, struct.pack("<IiiHHI", 40, 4, 2, 1, 16, 3))
    ce.heap = 0x8000
    assert ce.BitBlt([cerun.MEMORY_DC, 0, 0, 4, 2, 1, 0, 0, 0]) == 1  # no image yet: nothing written
    assert ce.CreateDIBSection([1, 0x600, 0, 0x700, 0, 0]) == 0xB2
    assert (ce.u32(0x700), ce.heap) == (0x8000, 0x18000)
    assert ce.BitBlt([0xD1, 0, 0, 4, 2, 1, 0, 0, 0]) == 1  # another DC: the image is untouched
    assert gdb.read(0x8000, 16) == bytes(16)
    assert ce.BitBlt([cerun.MEMORY_DC, 0, 0, 4, 2, 1, 0, 0, 0]) == 1
    assert gdb.read(0x8000, 18) == struct.pack("<H", 0x08 >> 3 << 11 | 0x04 >> 2 << 5 | 0xF8 >> 3) * 8 + bytes(2)
    gdb.write(0x600, struct.pack("<I", 44))
    with pytest.raises(cerun.RunError, match="biSize"):
        ce.CreateDIBSection([1, 0x600, 0, 0x700, 0, 0])
    ce.conditions.no_dib = ce.conditions.blit_fails = ce.conditions.no_pixels = True
    assert (ce.CreateDIBSection([1, 0x600, 0, 0x700, 0, 0]), ce.last_error) == (0, 8)
    assert (ce.BitBlt([cerun.MEMORY_DC, 0, 0, 4, 2, 1, 0, 0, 0]), ce.last_error) == (0, 87)
    assert ce.GetPixel([1, 0, 0]) == cerun.CLR_INVALID
    # Files are deleted only in the program's folder: one it wrote, one it was given, none twice.
    ce.inputs["\\MD\\given.stage"] = b""
    ce.report.files["\\MD\\made.stage"] = b""
    for name in ("given", "made"):
        assert ce.DeleteFileW([put_wide(gdb, 0x740, f"\\MD\\{name}.stage")]) == 1
    assert (ce.DeleteFileW([0x740]), ce.last_error) == (0, 2)
    assert ce.report.deleted == ["\\MD\\given.stage", "\\MD\\made.stage"]
    assert not ce.inputs and not ce.report.files
    with pytest.raises(cerun.RunError, match="deleted outside the program's folder"):
        ce.DeleteFileW([put_wide(gdb, 0x740, "\\Windows\\coredll.dll")])


def test_model_wsprintf_pads_and_the_command_line_helpers():
    gdb, ce = fake_ce()
    put_wide(gdb, 0x100, "%08x|%4u|%03d|%-|%x|%s|%c|%%|%5s")
    with pytest.raises(cerun.RunError, match="format %-"):
        ce.wsprintfW([0x800, 0x100, 0x1F, 7, 5, 0])
    put_wide(gdb, 0x100, "%08x|%4u|%03d|%x|%s|%c|%%|%5s|%2d")
    put_wide(gdb, 0x180, "ab")
    assert ce.wsprintfW([0x800, 0x100, 0x1F, 7, 5, 0xBEEF, 0x180, 0x41, 0x180, 0xFFFFFFFF]) == 38
    assert ce.wide(0x800) == "0000001f|   7|005|beef|ab|A|%|   ab|-1"
    assert cerun.messages("timer*2,tap:700:30,timer") == [TIMER, TIMER, tap(700), TIMER]
    demo = cerun.demo_scenes()
    assert [scene.turns for scene in demo] == [3, 1]
    assert demo[1].foreground == demo[1].windows[0].handle
    assert demo[1].windows[0].children[0].title == "Play"
