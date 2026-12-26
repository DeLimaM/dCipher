"""The contract with the program of the head unit (contract/): its list of values, its limits and its examples, against
the firmware that writes the records and the reference reader."""

import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CONTRACT = ROOT / "contract"
KEY = ROOT / "firmware" / "components" / "key" / "core"
PAGE = (CONTRACT / "README.md").read_text(encoding="utf-8")


def reader():
    spec = importlib.util.spec_from_file_location("values_file", CONTRACT / "values_file.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


values_file = reader()
EXAMPLES = values_file.examples()


def defined(header, name):
    return int(re.search(rf"#define {name} (\d+)", header.read_text(encoding="utf-8"))[1])


def test_limits_are_those_of_the_firmware():
    assert defined(KEY / "record.h", "RECORD_SIZE") == values_file.SIZE
    assert defined(KEY / "record.h", "RECORD_VALUE_CHARS") == values_file.VALUE_CHARS
    livecore = ROOT / "firmware" / "components" / "livecore" / "include" / "livecore.h"
    assert f"1 to {defined(livecore, 'LIVE_KEY_SIZE') - 1} characters" in PAGE
    assert f"room for {defined(livecore, 'LIVE_MAX_OUTPUTS')} values" in PAGE
    size = re.search(r"#define KEYDISK_EXE_MAX \((\d+)u \* 1024 \* 1024\)", (KEY / "keydisk.h").read_text())[1]
    assert f"{size} MiB at most" in PAGE


def test_keys_are_unique_and_every_value_says_what_it_is():
    values = values_file.CONTRACT["values"]
    assert len(set(values_file.KEYS)) == len(values)
    assert all(re.fullmatch(r"[a-z0-9_]{1,19}", value["key"]) and value["meaning"] for value in values)


@pytest.mark.parametrize("name", EXAMPLES)
def test_reference_reader_judges_each_example_as_written(name):
    record, expected = EXAMPLES[name]
    if "refused" in expected:
        with pytest.raises(ValueError, match=r"whole record|wrong sum|less than"):
            values_file.decode(record)
    else:
        assert values_file.decode(record) == (expected["number"], expected["values"])


def test_examples_cover_every_value_a_missing_one_and_an_unknown_one():
    accepted = [set(example["values"]) for _, example in EXAMPLES.values() if "values" in example]
    known = set(values_file.KEYS)
    assert known in accepted and any(keys < known for keys in accepted) and any(keys - known for keys in accepted)
    assert any("refused" in example for _, example in EXAMPLES.values())


def test_the_record_shown_in_the_page_is_a_real_one():
    shown = re.search(r"^DCV1 .*?^END [^\n]*\n", PAGE, re.S | re.M)[0]
    assert values_file.decode(shown.encode().ljust(values_file.SIZE, b"\n"))[0] == 1287


@pytest.mark.parametrize("line", ["start", "state ", "seq ", "read:"])
def test_the_lines_the_board_counts_are_in_the_page(line):
    counted = re.findall(r'starts_with\(text, n, "([^"]+)"\)', (KEY / "probe.c").read_text(encoding="utf-8"))
    assert len(counted) == 4 and line in counted
    assert f"| `{line}" in PAGE


def test_record_layout_and_round_trip():
    record = values_file.encode(42, {"battery": "14.1", "fuel_l100": "6.4"})
    assert len(record) == 1024
    body = b"DCV1 42\nfuel_l100 6.4\nbattery 14.1\n"  # the order of values.json, not the caller's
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


def test_feed_rewrites_the_record_with_a_new_sequence(tmp_path, capsys):
    target = tmp_path / "values.txt"
    assert values_file.main(["feed", str(target), "--rate", "50", "--seconds", "0.1"]) == 0
    count = int(capsys.readouterr().out.split()[0])
    assert count >= 2
    assert values_file.decode(target.read_bytes())[0] == count
    assert target.stat().st_size == 1024
