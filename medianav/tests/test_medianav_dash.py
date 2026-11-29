"""medianav dashboard: the values file (src/values.h, values.c, tools/values_file.py) and dash.exe.

The key list of values.h is checked against definitions.yaml; the C reader, built for the host with
AddressSanitizer, against the Python writer; dash.exe runs in QEMU through cerun.py with the values file changing
between messages. The run in the virtual unit, from a USB key, is in test_medianav_vm.py.
"""

import importlib.util
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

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
TAB_Y = 440
TABS = {"Drive": 60, "Engine": 193, "Trip": 326, "Dynamics": 460, "Link": 593, "Exit": 740}


def test_keys_units_and_statuses_follow_the_signal_definitions():
    definitions = yaml.safe_load(DEFINITIONS.read_text(encoding="utf-8"))
    signals = {s["name"]: s for section in ("signals", "derived", "broadcast") for s in definitions[section]}
    for key, _label, unit, status in values_file.value_list():
        if key.startswith("link_"):
            continue  # from the producer, not from the car
        assert key in signals, f"{key} is not a signal of definitions.yaml"
        assert unit == str(signals[key].get("unit", "")), key
        assert status == signals[key].get("status", ""), key


def test_header_constants_and_key_list():
    assert values_file.constants() == {"VALUES_SIZE": values_file.SIZE, "VALUE_CHARS": values_file.VALUE_CHARS}
    keys = values_file.KEYS
    assert len(keys) == len(set(keys)) == 23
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
    source = (MEDIANAV / "src" / "dash.c").read_text(encoding="utf-8")
    pages = source[source.index("static const Page pages[]") : source.index("_Static_assert")]
    ids = re.findall(r'X\((\w+), "', (MEDIANAV / "src" / "values.h").read_text(encoding="utf-8"))
    assert len(ids) == len(values_file.KEYS)
    assert [name for name in ids if f"V_{name}" not in pages] == []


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


def run_dash(program, script, inputs, **conditions):
    report = cerun.run(program, script, MODULE, inputs, conditions=cerun.Conditions(**conditions))
    log = [line.split(" ", 1)[1] for line in report.files[LOG].decode().splitlines()]
    return report, log


def test_dash_pages_show_their_values_labels_and_units(dash):
    record = values_file.encode(7, values_file.demo(0, 10))
    script = [TIMER, tap("Engine"), tap("Trip"), tap("Dynamics"), tap("Link"), tap("Drive"), tap("Exit")]
    report, log = run_dash(dash, script, {VALUES: record})
    assert report.exit_code == 0
    assert log == [
        "start",
        VALUES,
        "window created, off-screen drawing",
        "seq 7",
        "state no file -> live",
        "Engine",
        "Trip",
        "Dynamics",
        "Link",
        "Drive",
        "Exit",
        "exit",
    ]
    texts = report.texts
    for page in ("Drive", "Engine", "Trip", "Dynamics", "Link"):
        assert page in texts
    for label in ("Consumption", "Boost", "Coolant", "DPF soot", "Fuel in tank", "Lateral", "Brake pressure"):
        assert label in texts, label
    for value in ("9.5", "0.00", "40", "12.4", "57", "8350", "0.11", "1480", "Records", "Bad reads"):
        assert value in texts, value
    assert texts.count("[unverified]") == 3  # soot and regenerations on Engine, fuel in tank on Trip
    assert texts.count("[unseen]") == 1  # DPF warning on Engine
    assert "°C" in texts and "L/100km" in texts
    assert any(text.startswith("LIVE ") for text in texts)
    assert "DPF CLOGGED" not in texts


def test_dash_follows_new_records_and_drops_torn_ones(dash):
    first = values_file.encode(1, {"fuel_l100": "6.4", "dpf_warning": "0"})
    second = values_file.encode(2, {"fuel_l100": "7.1", "dpf_warning": "1"})
    torn = values_file.encode(3, {"fuel_l100": "9.9", "dpf_warning": "1"}).replace(b"END 3 ", b"END 4 ")
    script = [TIMER, TIMER, TIMER, TIMER, tap("Link"), tap("Exit")]
    changes = {1: {VALUES: second}, 2: {VALUES: torn}}
    report, log = run_dash(dash, script, {VALUES: first}, changes=changes)
    assert report.exit_code == 0
    texts = report.texts
    assert "6.4" in texts and "7.1" in texts and "9.9" not in texts
    assert texts.index("6.4") < texts.index("7.1")
    assert "DPF CLOGGED" in texts  # from the second record, kept while the torn one is dropped
    assert "seq 1" in log and "read: 1024 bytes, torn" in log
    last_label = len(texts) - 1 - texts[::-1].index("Bad reads")
    assert texts[last_label + 1] == "2"  # two timers read the torn record


def test_dash_without_values_file_says_so(dash):
    report, log = run_dash(dash, [TIMER, TIMER, tap("Exit")], {})
    assert report.exit_code == 0
    assert "NO FILE" in report.texts
    assert report.texts.count("--") >= 6
    assert not any(line.startswith("state") for line in log)  # it starts as "no file" and stays so


def test_dash_with_a_bad_values_file_says_so(dash):
    report, log = run_dash(dash, [TIMER] * 10 + [tap("Exit")], {VALUES: b"garbage" * 200})
    assert "BAD FILE" in report.texts
    assert "state no file -> bad file" in log
    assert log.count("read: 1024 bytes, bad header") == 11  # the first read and ten timers
    report, log = run_dash(dash, [TIMER, tap("Exit")], {VALUES: b"short"})
    assert "read: 5 bytes, short" in log and "NO FILE" in report.texts


def test_dash_greys_then_flags_values_that_stop_changing(dash):
    record = values_file.encode(1, {"fuel_l100": "6.4"})
    report, log = run_dash(dash, [TIMER] * 8 + [tap("Exit")], {VALUES: record}, tick_step=500)
    assert "state live -> stale" in log and "state stale -> no data" in log
    assert any(text.startswith("STALE ") for text in report.texts)
    assert any(text.startswith("NO DATA ") for text in report.texts)
    last_header = max(i for i, text in enumerate(report.texts) if text.startswith("NO DATA "))
    assert "6.4" in report.texts[last_header:]  # the last value stays on screen, greyed


def test_dash_closes_when_its_key_is_pulled_out(dash):
    record = values_file.encode(1, {"fuel_l100": "6.4"})
    report, log = run_dash(dash, [TIMER] * 6, {VALUES: record}, tick_step=400, key_pulled_after=1)
    assert report.exit_code == 0
    assert log[-2:] == ["own file gone: key pulled out", "exit"]


def test_dash_record_vanishing_keeps_the_last_values(dash):
    record = values_file.encode(1, {"battery": "14.1"})
    script = [TIMER, TIMER, tap("Engine"), tap("Exit")]
    report, log = run_dash(dash, script, {VALUES: record}, changes={1: {VALUES: None}})
    assert "read: 0 bytes, short" in log
    engine = report.texts[report.texts.index("Engine", report.texts.index("Exit")) :]
    assert "14.1" in engine
