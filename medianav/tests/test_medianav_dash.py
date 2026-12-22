"""medianav dashboard: the values file (src/values.h, values.c, tools/values_file.py) and dash.exe.

The key list of values.h is checked against definitions.yaml; the C reader, built for the host with
AddressSanitizer, against the Python writer; dash.exe runs in QEMU through cerun.py with the values file changing
between messages. The run in the virtual unit, from a USB key, is in test_medianav_vm.py.
"""

import importlib.util
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from gl_libraries import libraries, store

from dcipher.domain.analysis.measure_catalog import MEASURE_BY_ID
from dcipher.domain.boardtables.dashboard_table import KEYS

MEDIANAV = Path(__file__).resolve().parents[1]
DEFINITIONS = MEDIANAV.parent / "definitions.yaml"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, MEDIANAV / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses look their module up while the class is created
    spec.loader.exec_module(module)
    return module


cerun = _load("cerun")
values_file = _load("values_file")
TOOLS = all(shutil.which(tool) for tool in ("clang-20", "lld-link-20", "llvm-dlltool-20", "make"))
QEMU = shutil.which("qemu-system-mipsel")
MODULE = "\\MD\\ULC2_recovery.exe"
VALUES = "\\MD\\values.txt"
LOG = "\\MD\\ULC2_recovery.log"
TAB_Y = 450
TABS = {"Home": 54, "Drive": 224, "Stats": 455, "Debug": 685}


def test_keys_units_and_statuses_follow_the_signal_definitions():
    """A key has its signal's unit, or its measure's when the measure converts the signal (power)."""
    definitions = yaml.safe_load(DEFINITIONS.read_text(encoding="utf-8"))
    signals = {s["name"]: s for section in ("signals", "derived", "broadcast") for s in definitions[section]}
    converted = 0
    for key, _label, unit, status in values_file.value_list():
        if key.startswith("link_"):
            continue  # from the producer, not from the car
        assert key in signals, f"{key} is not a signal of definitions.yaml"
        measure = MEASURE_BY_ID[KEYS[key]]
        factor = next((src.factor for src in measure.sources if src.signal == key), 1)
        converted += factor != 1
        assert unit == (measure.unit if factor != 1 else str(signals[key].get("unit", ""))), key
        assert status == signals[key].get("status", ""), key
    assert converted == 1  # power in hp


def test_header_constants_and_key_list():
    assert values_file.constants() == {"VALUES_SIZE": values_file.SIZE, "VALUE_CHARS": values_file.VALUE_CHARS}
    keys = values_file.KEYS
    assert len(keys) == len(set(keys)) == 24
    assert all(len(key) <= 20 for key in keys)


def test_record_layout_and_round_trip():
    record = values_file.encode(42, {"battery": "14.1", "fuel_l100": "6.4"})
    assert len(record) == 1024
    body = b"DCV1 42\nfuel_l100 6.4\nbattery 14.1\n"  # VALUE_LIST order, not the caller's
    assert record.startswith(body + f"END 42 {sum(body):04x}\n".encode())
    assert record.rstrip(b"\n").endswith(f"{sum(body):04x}".encode())
    assert values_file.decode(record) == (42, {"fuel_l100": "6.4", "battery": "14.1"})


def test_demo_records_hold_every_key_and_fit_with_the_longest_values():
    for step in (0, 150, 250, 450, 599):
        seq, decoded = values_file.decode(values_file.encode(step + 1, values_file.demo(step, 10)))
        assert seq == step + 1 and set(decoded) == set(values_file.KEYS)
    longest = values_file.encode(0xFFFFFFFF, {key: "9" * values_file.VALUE_CHARS for key in values_file.KEYS})
    assert len(longest) == 1024 and longest.endswith(b"\n")


@pytest.mark.parametrize(
    ("seq", "values", "message"),
    [
        (0, {}, "out of"),
        (1 << 32, {}, "out of"),
        (1, {"battery": ""}, "printable"),
        (1, {"battery": "14 1"}, "printable"),
        (1, {"battery": "123456789012"}, "printable"),
        (1, {"wheel_fl": "1"}, "unknown keys"),
    ],
)
def test_encode_refuses_what_the_reader_would_drop(seq, values, message):
    with pytest.raises(ValueError, match=message):
        values_file.encode(seq, values)


def test_write_in_place_keeps_the_file_size_and_find_locates_the_record(tmp_path):
    image = tmp_path / "key.img"
    image.write_bytes(bytes(8192))
    values_file.main(["write", str(image), "battery=12.5", "--seq", "3", "--offset", "4096"])
    assert image.stat().st_size == 8192
    assert values_file.find(image) == 4096
    assert values_file.decode(image.read_bytes()[4096:]) == (3, {"battery": "12.5"})
    empty = tmp_path / "empty.img"
    empty.write_bytes(bytes(1024))
    with pytest.raises(ValueError, match="no record"):
        values_file.find(empty)


def test_write_without_values_gives_the_demo_record_and_find_prints_its_offset(tmp_path, capsys):
    image = tmp_path / "key.img"
    image.write_bytes(bytes(4096))
    assert values_file.main(["write", str(image), "--offset", "2048"]) == 0
    assert values_file.decode(image.read_bytes()[2048:]) == (1, values_file.demo(0, 10))
    assert values_file.main(["find", str(image)]) == 0
    assert capsys.readouterr().out.split() == ["2048"]


def test_every_key_is_on_a_page():
    """Each key is read by the drawing of a tab."""
    source = (MEDIANAV / "src" / "dash.c").read_text(encoding="utf-8")
    pages = source[source.index("/* ---- Pages ---- */") : source.index("/* Processor time of this thread")]
    ids = re.findall(r'X\((\w+), "', (MEDIANAV / "src" / "values.h").read_text(encoding="utf-8"))
    assert len(ids) == len(values_file.KEYS)
    assert [name for name in ids if f"V_{name})" not in pages and f"V_{name}]" not in pages] == []


def test_feed_rewrites_the_record_with_a_new_sequence(tmp_path, capsys):
    target = tmp_path / "values.txt"
    assert values_file.main(["feed", str(target), "--rate", "50", "--seconds", "0.1"]) == 0
    count = int(capsys.readouterr().out.split()[0])
    assert count >= 2
    assert values_file.decode(target.read_bytes())[0] == count
    assert target.stat().st_size == 1024


def records_with_faults():
    """(name, bytes, expected line of values_test) in the order the host test parses them."""
    good = values_file.encode(5, {"fuel_l100": "6.4", "battery": "14.1"})
    held = "ok 5 fuel_l100=6.4 battery=14.1"
    torn = good.replace(b"END 5 ", b"END 6 ")
    bad_sum = good.replace(b"battery 14.1", b"battery 14.2")
    long_value = values_file.encode(9, {"battery": "1"}).replace(b"battery 1\n", b"battery 123456789012\n", 1)
    unknown = values_file.encode(7, {"battery": "13.9"}).replace(b"DCV1 7\n", b"DCV1 7\nfuture_key 5\n", 1)
    body = unknown[: unknown.index(b"END ")]
    unknown = (body + f"END 7 {sum(body) & 0xFFFF:04x}\n".encode()).ljust(1024, b"\n")
    return [
        ("good", good, held),
        ("short", good[:1023], "short 5 fuel_l100=6.4 battery=14.1"),
        ("torn", torn, "torn 5 fuel_l100=6.4 battery=14.1"),
        ("bad_sum", bad_sum, "bad sum 5 fuel_l100=6.4 battery=14.1"),
        ("header", b"DCV2 5\n" + good[7:], "bad header 5 fuel_l100=6.4 battery=14.1"),
        ("zero", good.replace(b"DCV1 5\n", b"DCV1 0\n"), "bad header 5 fuel_l100=6.4 battery=14.1"),
        ("huge_seq", b"DCV1 4294967296\n" + bytes(1008), "bad header 5 fuel_l100=6.4 battery=14.1"),
        ("long_value", long_value, "bad line 5 fuel_l100=6.4 battery=14.1"),
        ("no_space", good.replace(b"battery 14.1", b"battery_14.1"), "bad line 5 fuel_l100=6.4 battery=14.1"),
        ("no_end", good[:20] + b"\n" * 1004, "torn 5 fuel_l100=6.4 battery=14.1"),
        ("cut_line", b"DCV1 5\nbattery" + b"x" * 1010, "torn 5 fuel_l100=6.4 battery=14.1"),
        ("unknown", unknown, "ok 7 battery=13.9"),  # unknown key skipped, absent value emptied
        ("longer", values_file.encode(8, {"battery": "1"}) + b"tail", "ok 8 battery=1"),
    ]


@pytest.mark.skipif(not shutil.which("clang-20"), reason="clang-20 missing")
def test_c_reader_agrees_with_the_writer_and_keeps_the_last_good_record(tmp_path):
    program = tmp_path / "values_test"
    sources = [MEDIANAV / "tests" / "medianav_host" / "values_test.c", MEDIANAV / "src" / "values.c"]
    flags = ["-fshort-wchar", "-fsanitize=address,undefined", "-g", "-Wall", "-Wextra", "-Werror"]
    includes = [f"-I{MEDIANAV / 'include'}", f"-I{MEDIANAV / 'src'}"]
    subprocess.run(["clang-20", *flags, *includes, *map(str, sources), "-o", str(program)], check=True)
    cases = records_with_faults()
    paths = []
    for name, data, _ in cases:
        (tmp_path / name).write_bytes(data)
        paths.append(str(tmp_path / name))
    result = subprocess.run([str(program), *paths], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines() == [expected for *_, expected in cases]
    full = values_file.demo(123, 10)
    (tmp_path / "full").write_bytes(values_file.encode(124, full))
    result = subprocess.run([str(program), str(tmp_path / "full")], capture_output=True, text=True, check=True)
    shown = dict(item.split("=") for item in result.stdout.split()[2:])
    assert shown == full


UNIT_SHOTS = Path(
    os.environ.get("MEDIANAV_UNIT_SHOTS", Path.home() / ".local/share/voiture-ecu/medianav-unite-2026-11-24/winprobe")
)
# Captures of that run that show the home screen, under the probe's banner (at the top, or at the bottom) and, for
# shot 23, under the volume popup; the others show other screens, the USB popup, or the navigation.
UNIT_HOME_SHOTS = {3, 8, 12, 14, 18, 20, 22, 23, 24, 25, 26, 27, 28, 32}


def bmp565(pixels, width=800, height=480, base=(0, 0, 0)):
    """A 16-bit BMP as winprobe.exe writes it, from {(x, y): (r, g, b)} over a plain colour."""
    stride = (width * 2 + 3) & ~3

    def word(colour):
        red, green, blue = colour
        return (red >> 3) << 11 | (green >> 2) << 5 | blue >> 3

    rows = []
    for y in range(height - 1, -1, -1):
        row = b"".join(struct.pack("<H", word(pixels.get((x, y), base))) for x in range(width))
        rows.append(row.ljust(stride, b"\0"))
    bits = b"".join(rows)
    header = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 16, 3, len(bits), 0, 0, 0, 0)
    masks = struct.pack("<III", 0xF800, 0x07E0, 0x001F)
    offset = 14 + len(header) + len(masks)
    return b"BM" + struct.pack("<IHHI", offset + len(bits), 0, 0, offset) + header + masks + bits


@pytest.fixture(scope="module")
def home_test(tmp_path_factory):
    if not shutil.which("clang-20"):
        pytest.skip("clang-20 missing")
    program = tmp_path_factory.mktemp("home-test") / "home_test"
    sources = [MEDIANAV / "tests" / "medianav_host" / "home_test.c", MEDIANAV / "src" / "home.c"]
    flags = ["-fshort-wchar", "-fsanitize=address,undefined", "-g", "-Wall", "-Wextra", "-Werror"]
    includes = [f"-I{MEDIANAV / 'include'}", f"-I{MEDIANAV / 'src'}"]
    subprocess.run(["clang-20", *flags, *includes, *map(str, sources), "-o", str(program)], check=True)
    return program


def classify(program, paths):
    result = subprocess.run([str(program), *map(str, paths)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.split()


def test_home_check_wants_every_point_and_tolerates_the_16_bit_screen(home_test, tmp_path):
    def colours(rgb):
        return (rgb & 0xFF, rgb >> 8 & 0xFF, rgb >> 16)

    points = {(x, y): colours(colour) for x, y, colour in home_points()}
    cases = {"home": points, "blank": {}}
    for i, ((x, y), (r, g, b)) in enumerate(points.items()):
        cases[f"off{i}"] = {**points, (x, y): (min(r + 32, 255), g, b)}
    cases["near"] = {point: (min(r + 8, 255), max(g - 8, 0), b) for point, (r, g, b) in points.items()}
    paths = []
    for name, pixels in cases.items():
        (tmp_path / f"{name}.bmp").write_bytes(bmp565(pixels))
        paths.append(tmp_path / f"{name}.bmp")
    got = dict(zip(cases, classify(home_test, paths), strict=True))
    assert got.pop("home") == "home" and got.pop("near") == "home"
    assert set(got.values()) == {"other"}, got
    # The points sit outside the Radio tile, which the dashboard's own tile covers.
    tile = re.findall(r"#define RADIO_(\w+) (\d+)", (MEDIANAV / "src" / "home.h").read_text(encoding="utf-8"))
    edges = {name: int(value) for name, value in tile}
    for x, y in points:
        assert not (edges["LEFT"] <= x < edges["RIGHT"] and edges["TOP"] <= y < edges["BOTTOM"]), (x, y)


@pytest.mark.skipif(not UNIT_SHOTS.is_dir(), reason="screen captures of the unit (24/11 window probe run) missing")
def test_home_check_tells_the_home_screen_in_the_unit_captures(home_test):
    shots = sorted(UNIT_SHOTS.glob("shot-*.bmp"))
    assert len(shots) == 32
    got = classify(home_test, shots)
    home = {int(path.stem.split("-")[1]) for path, answer in zip(shots, got, strict=True) if answer == "home"}
    assert home == UNIT_HOME_SHOTS


def test_model_invalidate_queues_one_paint_and_changes_follow_the_script():
    gdb = MemGdbForDash()
    conditions = cerun.Conditions(changes={1: {VALUES: b"new"}, 2: {VALUES: None}})
    ce = cerun.FakeCE(gdb, [(cerun.WM_TIMER, 1, 0)] * 3, MODULE, {VALUES: b"old"}, conditions=conditions)
    ce.windows[0x10] = cerun.Window(0x10, 0x1000, "dCipherDash", visible=True)
    ce.queue = [(None, cerun.WM_TIMER, 1, 0)] * 3
    ce.InvalidateRect([0x10, 0, 0])
    ce.InvalidateRect([0x10, 0, 0])
    assert ce.queue[0] == (0x10, cerun.WM_PAINT, 0, 0) and ce.queue.count(ce.queue[0]) == 1
    seen = []
    while ce.queue:
        ce.GetMessageW([0x100])
        seen.append(ce.content(VALUES))
    assert seen == [b"old", b"old", b"new", None]  # the paint, then one timer per state of the file
    with pytest.raises(cerun.RunError, match="not a window of the program"):
        ce.InvalidateRect([0x20, 0, 0])
    ce.conditions.tick_step = 250
    assert ce.GetTickCount([]) + 250 == ce.GetTickCount([])


class MemGdbForDash:
    def __init__(self):
        self.memory = bytearray(0x1000)

    def read(self, address, size):
        return bytes(self.memory[address : address + size])

    def write(self, address, data):
        self.memory[address : address + len(data)] = data


@pytest.fixture(scope="module")
def dash(tmp_path_factory):
    if not (TOOLS and QEMU):
        pytest.skip("clang-20, lld tools, make or qemu-system-mipsel missing")
    build = tmp_path_factory.mktemp("medianav-build")
    target = build / "mips" / "dash.exe"
    subprocess.run(["make", "-s", "-C", str(MEDIANAV), f"BUILD={build}", str(target)], check=True, capture_output=True)
    return target


def tap(name):
    return (cerun.WM_LBUTTONDOWN, 1, (TAB_Y << 16) | TABS[name])


TIMER = (cerun.WM_TIMER, 1, 0)
TILE_TAP = (cerun.WM_LBUTTONDOWN, 1, (60 << 16) | 100)  # in the tile's own coordinates


def rgb(red, green, blue):
    return red | green << 8 | blue << 16


def home_points():
    """(x, y, COLORREF) of the home screen check, as src/home.c lists them."""
    source = (MEDIANAV / "src" / "home.c").read_text(encoding="utf-8")
    found = re.findall(r"\{(\d+), (\d+), RGB\((\d+), (\d+), (\d+)\)\}", source)
    return [(int(x), int(y), rgb(int(r), int(g), int(b))) for x, y, r, g, b in found]


HOME = cerun.Scene(pixels={(x, y): colour for x, y, colour in home_points()}, colour=rgb(0, 0, 0))
RADIO_SCREEN = cerun.Scene(colour=rgb(20, 26, 40))  # any screen other than home


def page_texts(texts, label):
    """Texts of the last whole drawing that shows a label, from the previous tab bar to its own."""
    drawings, start = [], 0
    for i in range(2, len(texts)):
        if texts[i - 2 : i + 1] == ["Drive", "Stats", "Debug"]:
            drawings.append(texts[start : i + 1])
            start = i + 1
    shown = [drawing for drawing in drawings if label in drawing]
    assert shown, label
    return shown[-1]


def run_dash(program, script, inputs, scenes=(HOME,), **conditions):
    conditions.setdefault("waits", True)
    report = cerun.run(program, script, MODULE, inputs, conditions=cerun.Conditions(scenes=list(scenes), **conditions))
    log = [line.split(" ", 1)[1] for line in report.files[LOG].decode().splitlines()]
    return report, log


def test_dash_tabs_show_their_values_labels_and_units(dash):
    record = values_file.encode(7, values_file.demo(0, 10))
    script = [TIMER, TILE_TAP, tap("Stats"), tap("Debug"), tap("Drive"), (cerun.WM_LBUTTONDOWN, 1, (200 << 16) | 400)]
    report, log = run_dash(dash, [*script, tap("Home")], {VALUES: record})
    assert report.waiting and report.exit_code is None  # Home hides the dashboard, the program stays
    assert [line for line in log if not line.startswith("home:")] == [
        "start",
        VALUES,
        "window created, off-screen drawing",
        "seq 7",
        "state no file -> live",
        "tile shown",
        "tile hidden",
        "gpu: waiting for the navigation, drawing with GDI meanwhile",
        "open",
        "Stats",
        "Debug",
        "Drive",
        "Home",
        "closed",
    ]
    stats, debug = page_texts(report.texts, "median"), page_texts(report.texts, "Value age")
    rows = ("Power", "Torque", "Load", "Boost", "Fuel, moving", "Tank", "Coolant", "Battery", "Charge")
    for label in (*rows, "min", "avg", "median", "max", "0 min", "14:32"):
        assert label in stats, label
    for label in ("Car", "Box", "Key", "Screen", "1480", "Drive draw", "Core 0", "Core 1", "Bad reads", "demo"):
        assert label in debug, label
    assert "DPF CLOGGED" not in report.texts


PLANE_CREATE, PLANE_DESTROY, PLANE_CONFIG, PLANE_ENABLE = 0x229C4C, 0x229C50, 0x229C74, 0x229C44
KEY_COLOUR = 0x229C5C
NAVIGATION_PLANE = (0x1EC, 0x4C58F9DF, 0x3064000, 1)


class Plane:
    """Registers of the screen plane that EGL uses, behind the display driver's escapes: those of the navigation at
    first. eglCreateWindowSurface sets the same ones when they are clear, and is refused the plane otherwise."""

    def __init__(self, registers=NAVIGATION_PLANE):
        self.registers = registers
        self.refused = False
        self.shown = 0
        self.escapes = {
            PLANE_CONFIG: self.config,
            PLANE_CREATE: self.create,
            PLANE_DESTROY: self.destroy,
            PLANE_ENABLE: self.enable,
            KEY_COLOUR: lambda ce, _data, out: ce.gdb.write(out, struct.pack("<II", 8, 0xFFFFFF)) or 1,
        }

    def config(self, ce, data, _out):
        assert struct.unpack("<8I", ce.gdb.read(data, 32)) == (2, 0, 0, 0, 0, 1, 0, 0)
        ce.gdb.write(data + 4, struct.pack("<4I", *self.registers))
        return 1

    def create(self, ce, data, _out):
        plane, *registers, flags = struct.unpack("<6I", ce.gdb.read(data, 24))
        assert (plane, flags) == (2, 2)
        self.registers = tuple(registers)
        return 1

    def enable(self, *_):
        self.shown += 1
        return 1

    def destroy(self, *_):
        self.registers = (0, 0, 0, 0)
        return 1

    def surface(self, *_):
        self.refused = any(self.registers)
        self.registers = NAVIGATION_PLANE
        return 0x5F

    def gone(self, *_):
        return self.destroy()


def gpu_libraries(plane, **changed):
    """The GPU's libraries on that plane, some exports answering otherwise."""
    libs = libraries({})
    libs["libEGL.dll"].update(eglCreateWindowSurface=plane.surface, eglDestroySurface=plane.gone)
    # Only the texture's size counts here: 512 x 512 texels are long to read back.
    libs["libGLESv2.dll"]["glTexImage2D"] = 0
    for name, answer in changed.items():
        libs["libEGL.dll" if name.startswith("egl") else "libGLESv2.dll"][name] = answer
    return libs


def run_gpu(dash, script, plane, **conditions):
    libs = conditions.pop("libraries", None) or gpu_libraries(plane)
    record = {VALUES: values_file.encode(1, DRIVING)}
    return run_dash(dash, script, record, libraries=libs, escapes=plane.escapes, **conditions)


def called(report, name):
    return [args for export, args in report.library_calls if export == name]


def test_dash_draws_with_the_gpu_on_the_plane_of_the_navigation(dash):
    """The plane is cleared for EGL to take it and left on when the dashboard closes, for the navigation to go on. Each
    frame is one draw of triangles, and GDI only paints the key colour."""
    plane = Plane()
    report, log = run_gpu(dash, [TIMER, TILE_TAP, tap("Stats"), tap("Debug"), tap("Home"), TIMER], plane)
    assert any(line.startswith("gpu: ready in ") for line in log), log
    assert not plane.refused and plane.registers == NAVIGATION_PLANE
    draws = called(report, "glDrawElements")
    assert [args[0] for args in draws] == [4] * len(draws) and len(draws) >= 3
    assert all(args[1] % 3 == 0 and args[2] == 0x1403 for args in draws)
    # The last swap, at the closing, has no triangle.
    assert len(called(report, "eglSwapBuffers")) == len(draws) + 1
    assert [args[:5] for args in called(report, "glVertexAttribPointer")[:2]] == [
        [0, 4, 0x1402, 0, 12],
        [1, 4, 0x1401, 1, 12],
    ]
    assert not any("drawing with GDI" in line for line in log)


WAITING = "gpu: waiting for the navigation, drawing with GDI meanwhile"


def test_dash_turns_to_the_gpu_while_open_once_the_navigation_has_started(dash):
    """GDI draws until the navigation's plane is set up; the dashboard then goes on with the GPU without being
    closed."""
    plane = Plane((0, 0, 0, 0))
    config, seen = plane.config, []

    def later(ce, data, out):
        seen.append(plane.registers)
        if len(seen) == 3:
            plane.registers = NAVIGATION_PLANE
        return config(ce, data, out)

    plane.escapes[PLANE_CONFIG] = later
    report, log = run_gpu(dash, [TIMER, TILE_TAP, *[TIMER] * 12], plane, tick_step=300)
    ready = next(i for i, line in enumerate(log) if line.startswith("gpu: ready in "))
    assert log.count(WAITING) == log.count("open") == 1 and log.index("open") < ready
    assert "closed" not in log and called(report, "glDrawElements")
    assert not plane.refused and plane.registers == NAVIGATION_PLANE


def test_dash_takes_the_gpu_when_the_navigation_never_starts(dash):
    """After a minute, and not before."""
    script = [TIMER, TILE_TAP, *[TIMER] * 12]
    early, late = Plane((0, 0, 0, 0)), Plane((0, 0, 0, 0))
    _report, log = run_gpu(dash, script, early, tick_step=300)
    assert WAITING in log and not any(line.startswith("gpu: ready") for line in log)
    report, log = run_gpu(dash, script, late, tick_step=1500)
    ready = next(i for i, line in enumerate(log) if line.startswith("gpu: ready in "))
    assert log.index(WAITING) < log.index("open") < ready
    assert called(report, "glDrawElements") and late.shown
    codes = [code for code, _ in report.escapes]
    assert PLANE_DESTROY not in codes and PLANE_CREATE not in codes


def test_dash_sets_the_plane_up_again_after_the_navigation_ended(dash):
    plane = Plane()
    libs = gpu_libraries(plane)
    swaps = []

    def swap(*_):
        swaps.append(1)
        if len(swaps) == 2:  # the black frame of the closing
            plane.destroy()
        return 1

    libs["libEGL.dll"]["eglSwapBuffers"] = swap
    script = [TIMER, TILE_TAP, tap("Home"), TIMER, TIMER, TILE_TAP]
    report, log = run_gpu(dash, script, plane, libraries=libs, tick_step=300)
    assert log.count("open") == 2 and plane.registers == NAVIGATION_PLANE
    codes = [code for code, _ in report.escapes]
    assert codes.count(PLANE_CREATE) == 1
    assert PLANE_ENABLE in codes[codes.index(PLANE_CREATE) :]


def test_dash_shows_the_plane_at_each_opening(dash):
    """The navigation hides the plane as it leaves the screen."""
    once, twice = Plane(), Plane()
    run_gpu(dash, [TIMER, TILE_TAP], once)
    _report, log = run_gpu(dash, [TIMER, TILE_TAP, tap("Home"), TIMER, TIMER, TILE_TAP], twice, tick_step=300)
    assert log.count("open") == 2 and twice.shown == once.shown + 1


@pytest.mark.parametrize(
    ("changed", "line"),
    [
        ({"eglCreateContext": 0}, "gpu: not started, drawing with GDI"),
        ({"glGetProgramiv": store(0)(2)}, "gpu: not started, drawing with GDI"),
        ({"eglSwapBuffers": 0}, "gpu: frame failed, drawing with GDI"),
    ],
)
def test_dash_draws_with_gdi_when_the_gpu_fails(dash, changed, line):
    plane = Plane()
    libs = gpu_libraries(plane, **changed)
    report, log = run_gpu(dash, [TIMER, TILE_TAP, TIMER, tap("Debug")], plane, libraries=libs)
    assert log.count(line) == 1, log
    assert "Value age" in report.texts  # the tab drawn on the window
    assert plane.registers == NAVIGATION_PLANE


def test_dash_leaves_a_slow_gpu_for_gdi(dash):
    plane = Plane()
    script, changes = fed([{**DRIVING, "power_kw": str(i)} for i in range(45)], [])
    _report, log = run_gpu(dash, script, plane, changes=changes, tick_step=120)
    assert any(re.fullmatch(r"gpu: 1\d\d ms a frame, \d+ triangles", line) for line in log), log
    assert log.count("gpu: too slow, drawing with GDI") == 1


def test_dash_starts_hidden_with_its_tile_over_the_radio_tile(dash):
    record = values_file.encode(1, {"speed_can": "50", "fuel_l100": "6.4"})
    report, log = run_dash(dash, [TIMER, TIMER], {VALUES: record})
    assert report.waiting
    home = [line for line in log if line.startswith("home:")]
    assert home == ["home: " + " ".join(f"{colour:06x}" for *_, colour in home_points())]
    assert "tile shown" in log and "open" not in log
    assert "SetForegroundWindow" not in report.calls  # the unit's home screen keeps the foreground
    assert "Dashboard" in report.texts  # the tile's label
    assert "SetWindowPos" in report.calls  # raised above the popups that came since


def test_dash_tile_stays_hidden_off_the_home_screen(dash):
    report, log = run_dash(dash, [TIMER, TILE_TAP, TIMER], {}, scenes=(RADIO_SCREEN,))
    assert report.waiting
    assert log[3].startswith("not home: ") and log[3].split()[2:] == ["281a14"] * 9  # COLORREF: blue byte first
    assert "tile shown" not in log and "open" not in log
    report, log = run_dash(dash, [TIMER], {}, no_pixels=True)
    assert log[3] == "not home: " + " ".join(["ffffffff"] * 9)


def test_dash_tile_hides_when_the_screen_changes_and_comes_back_home(dash):
    script = [TIMER, TIMER, TIMER, TIMER]
    changes = {1: RADIO_SCREEN, 3: HOME}
    report, log = run_dash(dash, script, {}, tick_step=300, scene_changes=changes)  # a check at every timer
    assert report.waiting
    assert [line for line in log if line.startswith("tile")] == ["tile shown", "tile hidden", "tile shown"]


def test_dash_tile_tapped_after_the_screen_changed_opens_nothing(dash):
    report, log = run_dash(dash, [TIMER, TILE_TAP], {}, scene_changes={1: RADIO_SCREEN})
    assert "SetForegroundWindow" not in report.calls
    assert log[-2:] == ["tile: tap off the home screen, ignored", "tile hidden"]
    assert "open" not in log


def test_dash_closed_then_reopened_from_the_tile(dash):
    record = values_file.encode(1, {"link_ram_kb": "1717"})
    script = [TIMER, TILE_TAP, tap("Debug"), tap("Home"), TIMER, TIMER, TILE_TAP, TIMER]
    report, log = run_dash(dash, script, {VALUES: record}, tick_step=300)
    tiles = [line for line in log if line in ("tile shown", "tile hidden", "open", "closed")]
    assert tiles == ["tile shown", "tile hidden", "open", "closed", "tile shown", "tile hidden", "open"]
    # The open dashboard reads its own window's pixels: not the home screen.
    assert "not home: " + " ".join(["ff00ff"] * 9) in log[log.index("open") :]
    assert report.texts[-1] != "Dashboard"  # the dashboard repainted last, on the page left open
    assert report.texts.count("Value age") == 2 and report.texts.count("1717") >= 2


def test_dash_reads_faster_and_goes_first_while_the_dashboard_is_open(dash):
    report, log = run_dash(dash, [TIMER, TILE_TAP, TIMER, tap("Home"), TIMER], {VALUES: values_file.encode(1, DRIVING)})
    assert "closed" in log and report.timers == [100, 25, 100] and report.priorities == [3, 2, 3]


def test_dash_covered_by_a_screen_of_the_unit_is_closed_when_home_shows(dash):
    covering_home = cerun.Scene(pixels=HOME.pixels, over=True)
    script = [TIMER, TILE_TAP, TIMER, TIMER, TIMER]
    report, log = run_dash(dash, script, {}, tick_step=300, scene_changes={2: covering_home})
    closed = log.index("covered by the home screen: closed")
    assert log.index("open") < closed and log[closed + 1] == "tile shown"
    assert "SetForegroundWindow" in report.calls and report.calls.count("SetForegroundWindow") == 1


@pytest.fixture(scope="module")
def dash_preview(tmp_path_factory):
    if not (TOOLS and QEMU):
        pytest.skip("clang-20, lld tools, make or qemu-system-mipsel missing")
    build = tmp_path_factory.mktemp("medianav-preview")
    target = build / "mips" / "dash.exe"
    command = ["make", "-s", "-C", str(MEDIANAV), f"BUILD={build}", "DEFINES=-DDASH_OPEN_AT_ONCE", str(target)]
    subprocess.run(command, check=True, capture_output=True)
    return target


def test_dash_preview_build_opens_at_once_without_a_tile(dash_preview):
    report, log = run_dash(dash_preview, [TIMER], {}, scenes=(RADIO_SCREEN,))
    assert "tile not created: dashboard opened at once" in log and "open" in log
    assert report.calls.count("CreateWindowExW") == 1


def test_cerun_command_line_ends_on_a_waiting_program(dash, capsys):
    assert cerun.main(["--module-path", MODULE, "--timer", str(dash)]) == 1  # without --waits: an error
    assert "the program would wait" in capsys.readouterr().err
    assert cerun.main(["--module-path", MODULE, "--timer", "--waits", str(dash)]) == 0
    out = capsys.readouterr().out
    assert out.rstrip().endswith("waiting for a message") and "not home: " in out


def test_dash_opens_at_once_without_its_tile(dash):
    record = values_file.encode(1, {"speed_can": "50", "fuel_l100": "6.4"})
    report, log = run_dash(dash, [TIMER, tap("Drive")], {VALUES: record}, window_limit=1)
    assert log[3:6] == ["seq 1", "state no file -> live", "tile not created: dashboard opened at once"]
    assert "open" in log and "Drive" in log
    assert "SetForegroundWindow" in report.calls


def test_dash_follows_new_records_and_drops_torn_ones(dash):
    first = values_file.encode(1, {"speed_can": "50", "fuel_l100": "6.4", "dpf_warning": "0"})
    second = values_file.encode(2, {"speed_can": "50", "fuel_l100": "7.1", "dpf_warning": "1"})
    torn = values_file.encode(3, {"speed_can": "50", "fuel_l100": "9.9", "dpf_warning": "1"}).replace(
        b"END 3 ", b"END 4 "
    )
    script = [TILE_TAP, TIMER, TIMER, TIMER, TIMER, tap("Debug")]
    changes = {2: {VALUES: second}, 3: {VALUES: torn}}
    report, log = run_dash(dash, script, {VALUES: first}, changes=changes)
    texts = report.texts
    assert "6.4" in texts and "7.1" in texts and "9.9" not in texts
    assert texts.index("6.4") < texts.index("7.1")
    assert "DPF CLOGGED" in texts  # from the second record, kept while the torn one is dropped
    assert "seq 1" in log and "read: 1024 bytes, torn" in log
    last_label = len(texts) - 1 - texts[::-1].index("Bad reads")
    assert texts[last_label + 1 : last_label + 3] == ["2", ""]  # two timers read the torn record


def test_dash_without_values_file_says_so(dash):
    report, log = run_dash(dash, [TILE_TAP, TIMER, TIMER], {})
    assert "NO FILE" in report.texts
    assert report.texts.count("--") >= 6
    assert not any(line.startswith("state") for line in log)  # it starts as "no file" and stays so


def test_dash_with_a_bad_values_file_says_so(dash):
    report, log = run_dash(dash, [TILE_TAP] + [TIMER] * 10, {VALUES: b"garbage" * 200})
    assert "BAD FILE" in report.texts
    assert "state no file -> bad file" in log
    assert log.count("read: 1024 bytes, bad header") == 11  # the first read and ten timers
    report, log = run_dash(dash, [TILE_TAP, TIMER], {VALUES: b"short"})
    assert "read: 5 bytes, short" in log and "NO FILE" in report.texts


def test_dash_reads_the_values_file_while_hidden(dash):
    """The key's probe counts the dashboard's reads: they go on with the dashboard closed."""
    record = values_file.encode(1, {"speed_can": "50", "fuel_l100": "6.4"})
    report, log = run_dash(dash, [TIMER] * 4, {VALUES: b"short"}, changes={2: {VALUES: record}})
    assert "open" not in log and "InvalidateRect" not in report.calls
    assert log.count("read: 5 bytes, short") == 3 and "seq 1" in log


def test_dash_greys_then_flags_values_that_stop_changing(dash):
    record = values_file.encode(1, {"speed_can": "50", "fuel_l100": "6.4"})
    report, log = run_dash(dash, [TILE_TAP] + [TIMER] * 24, {VALUES: record}, tick_step=200)
    assert "state live -> stale" in log and "state stale -> no data" in log
    assert "STALE" in report.texts and report.texts.count("NO DATA") == 1
    assert "6.4" in report.texts[report.texts.index("NO DATA") :]  # the last value stays on screen, greyed


def test_dash_ends_when_its_key_is_pulled_out(dash):
    record = values_file.encode(1, {"speed_can": "50", "fuel_l100": "6.4"})
    report, log = run_dash(dash, [TILE_TAP] + [TIMER] * 6, {VALUES: record}, tick_step=400, key_pulled_after=1)
    assert report.exit_code == 0 and not report.waiting
    assert log[-2:] == ["own file gone: key pulled out", "exit"]
    assert report.calls.count("DestroyWindow") == 2  # the dashboard, then its tile


def test_dash_record_vanishing_keeps_the_last_values(dash):
    record = values_file.encode(1, {"link_fps": "1717"})
    script = [TILE_TAP, TIMER, TIMER, tap("Debug")]
    report, log = run_dash(dash, script, {VALUES: record}, changes={2: {VALUES: None}})
    assert "read: 0 bytes, short" in log
    assert "1717" in page_texts(report.texts, "Value age")


@pytest.mark.parametrize(
    ("test", "sources"),
    [
        ("drive_test", ("drive.c", "drive_view.c", "trig.c")),
        ("stats_test", ("drive.c", "drive_view.c", "stats_view.c", "trig.c")),
        ("debug_test", ("drive.c", "drive_view.c", "debug_view.c", "trig.c")),
        ("mesh_test", ("mesh.c", "trig.c", "raster.c")),
    ],
)
def test_tab_rules_memories_and_pictures(tmp_path, test, sources):
    if not shutil.which("clang-20"):
        pytest.skip("clang-20 missing")
    program = tmp_path / test
    files = [MEDIANAV / "tests" / "medianav_host" / f"{test}.c", *(MEDIANAV / "src" / name for name in sources)]
    flags = ["-fshort-wchar", "-fsanitize=address,undefined", "-g", "-Wall", "-Wextra", "-Werror"]
    includes = [f"-I{MEDIANAV / 'include'}", f"-I{MEDIANAV / 'src'}"]
    subprocess.run(["clang-20", *flags, *includes, *map(str, files), "-o", str(program)], check=True)
    result = subprocess.run([str(program)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip().endswith(" 0 failures")


@pytest.mark.skipif(not (TOOLS and shutil.which("wine")), reason="clang-20, lld tools, make or wine missing")
def test_tabs_drawn_by_zones_are_the_whole_drawing(tmp_path):
    """drawtest.exe under Wine: every picture of the tabs of a made-up drive, drawn by zones over the previous
    one, has the pixels of the same picture drawn whole; drawn from the mesh of the GPU, it only differs along edges.
    MEDIANAV_DRAWINGS set to a folder keeps the last picture of each scene there."""
    target = tmp_path / "desktop" / "drawtest.exe"
    subprocess.run(["make", "-s", "-C", str(MEDIANAV), f"BUILD={tmp_path}", str(target)], check=True)
    prefix = os.environ.get("WINEPREFIX", str(Path.home() / ".cache/voiture-ecu/wine"))
    environment = {**os.environ, "WINEPREFIX": prefix, "WINEDEBUG": "-all"}
    result = subprocess.run(["wine", str(target)], env=environment, timeout=120, check=False)
    log = [line.split(" ", 1)[1] for line in target.with_suffix(".log").read_text().splitlines()]
    assert result.returncode == 0 and log[-1].endswith(" pictures, 0 differ"), log
    pictures = int(log[-1].split()[0])
    drawn = sum(int(found[1]) for line in log if (found := re.search(r"(\d+) zones drawn", line)))
    assert pictures > 1000 and drawn < pictures * 13 / 2  # most zones are left alone from one picture to the next
    scenes = {path.stem: path.read_bytes() for path in target.parent.glob("*.bmp")}
    # a picture per scene of the Drive tab, one per measure of the Stats tab's trace and one per state of the Debug tab,
    # each drawn by GDI and from the mesh
    meshes = [line for line in log if ": mesh of " in line]
    assert len(set(scenes.values())) == len(scenes) == 2 * len(meshes) == 2 * (13 + 8 + 4)
    assert all(", 0 dropped, " in line for line in meshes), meshes
    if os.environ.get("MEDIANAV_DRAWINGS"):
        for path in target.parent.glob("*.bmp"):
            shutil.copy(path, os.environ["MEDIANAV_DRAWINGS"])


DRIVING = {
    "power_kw": "41",
    "torque_can": "184",
    "boost_rel_bar": "0.92",
    "boost_sp_rel_bar": "0.98",
    "requested_torque": "210",
    "load_can": "64",
    "battery_soc": "84",
    "coolant_can": "79",
    "fuel_l100": "9.4",
    "fuel_inj_lh": "5.6",
    "speed_can": "60",
    "battery": "14.6",
    "lat_g": "0.32",
    "long_g": "0.12",
}


def drive_texts(dash, values, **conditions):
    """Texts of the last paint of the Drive page, opened from the tile on that record."""
    report, _log = run_dash(dash, [TIMER, TILE_TAP], {VALUES: values_file.encode(3, values)}, **conditions)
    return page_texts(report.texts, "Power"), report


def test_drive_tab_shows_its_values_with_their_targets_and_the_clock(dash):
    texts, _report = drive_texts(dash, DRIVING, local_time=(2026, 12, 3, 9, 5, 0))
    for shown in (
        ["Power", "41", "hp"],
        ["Load", "64", "%"],
        ["Torque", "184", "Nm", "210"],
        ["Fuel", "9.4", "L/100"],
        ["79", "\u00b0C", "Coolant"],
        ["14.6", "V", "84", "%"],
        ["Boost", "0.92", "bar", "0.98"],
    ):
        at = texts.index(shown[0])
        assert texts[at : at + len(shown)] == shown
    assert "09:05" in texts and "LIVE" not in texts
    for word in ("COLD", "WARM", "HOT", "LOW", "HIGH", "STALE", "NO DATA", "DPF CLOGGED"):
        assert word not in texts, word


def test_drive_tab_words_for_temperatures_and_dpf(dash):
    for coolant, word in (("34", "COLD"), ("98", "WARM"), ("106", "HOT")):
        texts, _ = drive_texts(dash, {**DRIVING, "coolant_can": coolant, "dpf_warning": "1"})
        assert word in texts and coolant in texts and "Coolant" not in texts and "DPF CLOGGED" in texts


def test_drive_tab_shows_litres_an_hour_up_to_10_km_h(dash):
    for speed, shown in (("10", ["Fuel", "5.6", "L/h"]), ("11", ["Fuel", "9.4", "L/100"])):
        texts, _ = drive_texts(dash, {**DRIVING, "speed_can": speed})
        assert texts[texts.index("Fuel") : texts.index("Fuel") + 3] == shown


def test_drive_tab_without_values_shows_dashes(dash):
    texts, _ = drive_texts(dash, {"battery": "14.1"})
    assert texts.count("--") == 7 and "14.1" in texts  # no mark, hence no figure, for the two targets


def test_drive_tab_draws_again_only_what_changed(dash):
    """A new record that changes the battery alone draws the coolant and battery zone, and nothing for the same
    values again."""
    script = [TIMER, TILE_TAP, TIMER, TIMER]
    # Each new record adds a point to the trail: the accelerations are left out of these ones.
    still = {key: value for key, value in DRIVING.items() if key not in ("lat_g", "long_g")}
    changes = {i: {VALUES: values_file.encode(3 + i, {**still, "battery": "14.2"})} for i in (2, 3)}
    report, _log = run_dash(dash, script, {VALUES: values_file.encode(3, still)}, changes=changes)
    after = report.texts[len(report.texts) - report.texts[::-1].index("Debug") :]
    assert after == ["79", "\u00b0C", "Coolant", "14.2", "V", "84", "%"]


def battery_drive(dash, volts, speed, timers, step):
    """Every text the Drive tab drew, fed a new record at each timer, `step` ms apart."""
    records = {
        i: {VALUES: values_file.encode(10 + i, {**DRIVING, "battery": volts, "speed_can": speed, "fuel_inj_lh": "0.0"})}
        for i in range(timers + 2)
    }
    script = [TIMER, TILE_TAP] + [TIMER] * timers
    report, _log = run_dash(dash, script, {VALUES: records[0][VALUES]}, changes=records, tick_step=step)
    return report.texts


def test_drive_page_battery_alerts_wait_while_the_voltage_stays_low(dash):
    assert "LOW" not in battery_drive(dash, "11.8", "60", 4, 2000)  # 1 min not reached
    assert "LOW" in battery_drive(dash, "11.8", "60", 30, 2000)
    assert "LOW" in battery_drive(dash, "12.3", "60", 70, 2000)  # under 12.5 V for 3 min, moving
    assert "LOW" not in battery_drive(dash, "12.3", "0", 70, 2000)  # engine stopped: no fuel flow, no speed
    assert "HIGH" in battery_drive(dash, "15.5", "60", 1, 100)


def test_drive_tab_says_stale_then_no_data_over_its_last_values(dash):
    record = values_file.encode(1, DRIVING)
    report, _log = run_dash(dash, [TILE_TAP] + [TIMER] * 24, {VALUES: record}, tick_step=200)
    stale = report.texts[report.texts.index("STALE") :]
    assert "41" in stale and "NO DATA" in stale and "210" not in stale  # the targets go


def test_debug_tab_follows_the_values_and_the_draws(dash):
    """Records at every timer: the rates, the ages and draws of the Drive tab, then the board silent."""
    script = [TIMER, TILE_TAP] + [TIMER] * 25 + [tap("Debug")] + [TIMER] * 25
    link = {"link_fps": "1338", "link_age_ms": "7", "link_cpu0": "41", "link_cpu1": "63"}
    changes = {i: {VALUES: values_file.encode(10 + i, {**DRIVING, **link, "power_kw": str(i)})} for i in range(28)}
    first = {VALUES: values_file.encode(1, DRIVING)}
    report, _log = run_dash(dash, script, first, changes=changes, tick_step=100)
    opened = page_texts(report.texts, "Value age")
    after = {name: opened[opened.index(name) + 1 : opened.index(name) + 4] for name in ("Car", "Drive draw", "Core 0")}
    assert after["Car"] == ["frames", "1338", "/s"] and after["Core 0"][0] == "41"
    assert after["Drive draw"][0].isdigit() and opened[opened.index("Value age") + 1].isdigit()
    assert opened[opened.index("records") + 1].isdigit() and opened[opened.index("draws") + 1].isdigit()
    later = report.texts[len(report.texts) - report.texts[::-1].index("Debug") :]
    assert later[len(later) - later[::-1].index("records")] == "0"  # the board writes nothing more
    assert "Drive draw" not in later  # its zone did not change


def fed(values_by_timer, before):
    """Script and file changes: the dashboard opened, `before` taps, then one timer per record of the list."""
    script = [TIMER, TILE_TAP, *before] + [TIMER] * len(values_by_timer)
    first = len(script) - len(values_by_timer)
    changes = {first + i: {VALUES: values_file.encode(100 + i, values)} for i, values in enumerate(values_by_timer)}
    return script, changes


TRACE_TAP = (cerun.WM_LBUTTONDOWN, 1, (100 << 16) | 300)


def stats_row(texts, name):
    """min, average, median and max of a measure, as last drawn."""
    at = len(texts) - 1 - texts[::-1].index(name)
    return texts[at + 1 : at + 5]


def test_stats_tab_counts_each_measure_over_the_trip(dash):
    idle = {**DRIVING, "fuel_level_l": "31", "speed_can": "0", "fuel_inj_lh": "0.8", "power_kw": "3"}
    moving = {**DRIVING, "fuel_level_l": "31", "power_kw": "52", "boost_rel_bar": "1.31"}
    script, changes = fed([idle] * 6 + [moving] * 6, [tap("Stats")])
    report, _log = run_dash(dash, script, {VALUES: values_file.encode(1, idle)}, changes=changes, tick_step=300)
    low, average, _median, high = stats_row(report.texts, "Power")
    assert (low, high) == ("3", "52") and 3 < int(average) < 52
    assert stats_row(report.texts, "Boost")[3] == "1.31"
    assert stats_row(report.texts, "Tank")[:2] == ["31", "L"]
    assert stats_row(report.texts, "Fuel, moving")[0] == "9.4"
    assert stats_row(report.texts, "Coolant") == ["79"] * 4


def test_stats_tab_tap_on_the_trace_shows_the_next_measure(dash):
    script = [TIMER, TILE_TAP, tap("Stats"), TRACE_TAP, (cerun.WM_LBUTTONDOWN, 1, (300 << 16) | 300)]
    report, log = run_dash(dash, script, {VALUES: values_file.encode(1, DRIVING)})
    assert log[-2:] == ["Stats", "Torque"]  # the tap on a row does nothing
    assert report.texts[-1] == "Torque"  # the trace alone is drawn again


def test_stats_tab_says_when_the_values_stop_and_draws_once_a_second(dash):
    script = [TIMER, TILE_TAP, tap("Stats")] + [TIMER] * 60
    report, _log = run_dash(dash, script, {VALUES: values_file.encode(1, DRIVING)}, tick_step=100)
    after = report.texts[report.texts.index("median") :]
    assert "STALE" in after and "NO DATA" in after
    assert after.count("Power") < 20  # drawn again for its figures or trace, not at every timer


def test_trip_keeps_counting_while_the_dashboard_is_closed(dash):
    moving = {**DRIVING, "power_kw": "52"}
    script, changes = fed([moving] * 6, [tap("Home")])
    script += [TILE_TAP, tap("Stats")]
    report, log = run_dash(dash, script, {VALUES: values_file.encode(1, DRIVING)}, changes=changes)
    assert "closed" in log
    assert stats_row(report.texts, "Power")[3] == "52"
