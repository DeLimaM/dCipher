"""The board's live decoding table (`LiveTable`) and its C core (firmware/components/livecore), replayed against
the NAS decoder: the same frames give the same samples, bit for bit, and the same shown values."""

import math
import random
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from dcipher.domain.analysis.counter_flow import L100_SIGNAL, RATE_SIGNAL, CounterFlow
from dcipher.domain.analysis.measure import Measure
from dcipher.domain.analysis.measure_catalog import MEASURE_BY_ID
from dcipher.domain.analysis.trip_series import TripSeries
from dcipher.domain.boardtables.dashboard_table import DASHBOARD_FLOW, KEYS, DashboardTable
from dcipher.domain.boardtables.flow import FLOW_RING, Flow
from dcipher.domain.boardtables.live_flow import LiveFlow
from dcipher.domain.boardtables.live_reference import LiveReference
from dcipher.domain.boardtables.live_table import MAX_OUTPUTS, LiveTable
from dcipher.domain.boardtables.live_table_error import LiveTableError
from dcipher.domain.boardtables.output import KEY_SIZE, Output
from dcipher.domain.boardtables.rpn_formula import RpnFormula
from dcipher.domain.boardtables.source import Source
from dcipher.infrastructure.definitions.definitions_parser import DefinitionsParser

ROOT = Path(__file__).resolve().parents[2]
LIVECORE = ROOT / "firmware" / "components" / "livecore"
CC = shutil.which("gcc") or shutil.which("clang")


def written(value, digits):
    """`value` as the board writes an output of `digits` decimals."""
    return Output("x", digits, ()).written(value)


def outputs_for(names, digits=2):
    """One output per signal, under its own name."""
    return [Output(n[:15], digits, (Source(n),)) for n in names]


BASE = """
version: "t1"
ecu: {tx_id: 0x7E0, rx_id: 0x7E8}
"""


@pytest.fixture(scope="module")
def replay(tmp_path_factory):
    if CC is None:  # pragma: no cover - every development machine has one
        pytest.skip("no C compiler")
    program = tmp_path_factory.mktemp("livecore") / "livecore_replay"
    flags = ["-std=c11", "-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-ffp-contract=off", "-g"]
    flags += ["-Wall", "-Wextra"]
    sources = [LIVECORE / "livecore.c", ROOT / "firmware" / "test" / "host" / "livecore_replay.c"]
    subprocess.run(
        [CC, *flags, "-Werror", f"-I{LIVECORE / 'include'}", *map(str, sources), "-o", str(program), "-lm"],
        check=True,
    )
    return program


def run_c(program, tmp_path, table_text, commands):
    path = tmp_path / "table.txt"
    path.write_text(table_text)
    result = subprocess.run(
        [str(program), str(path)], input="".join(commands), capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    blocks = result.stdout.split(".\n")
    assert blocks[-1] == ""
    return blocks[:-1]


def replay_both(program, tmp_path, defs, outputs, frames, packet_every=50, flow=None):
    """Feeds `frames` (ts, id, data) to the C core and to LiveReference; returns the number of samples compared."""
    table = LiveTable.of(defs, outputs, flow)
    in_table = {s["name"] for s in table.to_json()["signals"]}
    ref = LiveReference(defs, outputs, flow)
    commands, expected = [], []
    for i, (ts, can_id, data) in enumerate(frames):
        commands.append(f"f {ts.hex()} {can_id:X} {data.hex()}\n")
        # the NAS decodes every signal, the board only those of its table
        expected.append(("f", [s for s in ref.frame(ts, can_id, data) if s[0] in in_table]))
        if i % packet_every == 0:
            commands.append(f"p {i + 1}\n")
            expected.append(("p", (i + 1, ref.shown())))
    blocks = run_c(program, tmp_path, table.to_text(), commands)
    assert len(blocks) == len(expected)
    samples = 0
    for block, (kind, want) in zip(blocks, expected, strict=True):
        lines = block.splitlines()
        if kind == "f":
            got = [(name, float.fromhex(value)) for name, value in (line.split() for line in lines)]
            # same names, same values: bit for bit, the sign of zero included
            assert [(n, v.hex()) for n, v in got] == [(n, float(v).hex()) for n, v in want]
            samples += len(got)
        else:
            seq, shown = want
            assert lines == [f"DCL1 {seq}", *(f"{k} {v}" for k, v in shown)]
    return samples


def random_frames(defs, names, seed, count=6000):
    """Frames for the signals of `names`: broadcast frames with few distinct bytes (so that values repeat), answers
    to the polled signals alone or several to one answer, truncated or refused, and noise. Times on a 5 ms grid with
    repeats, so that `min_period` boundaries are hit exactly."""
    rnd = random.Random(seed)
    bc_ids = sorted({b.can_id for b in defs.broadcast if b.name in names}) or [0x123]
    polled = [s for s in defs.signals if s.name in names]

    def byte():
        return rnd.choice((0, 1, 0x80, 0xFF, rnd.randrange(256)))

    ts, frames = 1000.0, []
    for _ in range(count):
        ts += rnd.choice((0.0, 0.005, 0.005, 0.01, 0.035, 0.045, 0.1, 1.0))
        roll = rnd.random()
        if roll < 0.55 or not polled:
            can_id = rnd.choice(bc_ids)
            data = bytes(byte() for _ in range(rnd.choice((8, 8, 8, 2, 4, 0))))
        elif roll < 0.9:
            service = rnd.choice((0x01, 0x22))
            group = [s for s in polled if s.service == service] or polled
            service = group[0].service
            payload = bytearray([service + 0x40])
            for s in rnd.sample(group, min(len(group), rnd.choice((1, 1, 1, 2)))):
                ident = s.ident.to_bytes(2 if service == 0x22 else 1, "big")
                payload += ident + bytes(byte() for _ in range(s.nbytes - rnd.choice((0, 0, 0, 1))))
            if rnd.random() < 0.05 and service == 0x01:
                payload = bytearray([0x41, 0x00, 1, 2, 3, 4]) + payload[1:]  # supported-PID mask first
            payload = payload[:7]
            data = bytes([len(payload), *payload]).ljust(8, b"\x55")[: rnd.choice((8, 8, 8, 8, 4))]  # or cut short
            can_id = rnd.choice((0x7E8, 0x7E8, 0x7E9))
        elif roll < 0.95:
            can_id, data = 0x7E8, bytes([0x03, 0x7F, 0x22, 0x31, 0x55, 0x55, 0x55, 0x55])
        else:
            # noise: other identifiers, and flow control frames from an answer identifier (never reassembled)
            can_id = rnd.choice((0x7E8, 0x700, 0x7FF))
            data = bytes([0x30 + rnd.randrange(0xD0), *(byte() for _ in range(rnd.randrange(8)))])
        frames.append((ts, can_id, data))
    return frames


def test_every_signal_of_the_project_against_the_nas_decoder(replay, tmp_path, defs):
    names = [e.name for e in defs.all_entries()]
    total = 0
    for chunk in range(0, len(names), MAX_OUTPUTS):
        outputs = outputs_for(names[chunk : chunk + MAX_OUTPUTS])
        needed = {s["name"] for s in LiveTable.of(defs, outputs).to_json()["signals"]}
        total += replay_both(replay, tmp_path, defs, outputs, random_frames(defs, needed, seed=chunk))
    assert total > 20000


def test_dashboard_outputs_with_sources_and_factors(replay, tmp_path, defs):
    outputs = [
        Output("fuel_l100", 1, (Source("fuel_inj_l100"), Source("fuel_l100"))),
        Output("speed_can", 0, (Source("speed_can"),)),
        Output("brake_bar", 1, (Source("brake_pressure", 0.5),)),
        Output("boost_rel_bar", 2, (Source("boost_rel_bar"),)),
        Output("lat_g", 2, (Source("lat_g"),)),
    ]
    needed = {s["name"] for s in LiveTable.of(defs, outputs).to_json()["signals"]}
    assert {"fuel_qty_mg", "rpm_can", "speed_can", "fuel_rate", "boost_mbar", "baro_kpa"} <= needed
    replay_both(replay, tmp_path, defs, outputs, random_frames(defs, needed, seed=99, count=4000), packet_every=7)


def test_filters_offsets_and_caps_against_the_nas_decoder(replay, tmp_path, defs):
    """`valid` and `skip` drop a raw value as if not received (the source keeps the previous one, or gives way to the
    next source while it has none); factor then offset, then the cap."""
    outputs = [
        Output("coolant", 0, (Source("coolant_can", skip=(215, -40)),)),
        Output("dpf", 0, (Source("dpf_warning", valid=(1,)), Source("speed_can", 2, -3))),
        Output("speed", 1, (Source("speed_can", 0.5, 7.25),), cap=40),
        Output("lamps", 0, (Source("blinker_lamps", 100, -100, valid=(1, 2), skip=(2,)),), cap=-50.5),
    ]
    needed = {s["name"] for s in LiveTable.of(defs, outputs).to_json()["signals"]}
    replay_both(replay, tmp_path, defs, outputs, random_frames(defs, needed, seed=7, count=5000), packet_every=3)


def test_the_dashboard_table_is_the_catalogue(replay, tmp_path, defs):
    """The board's outputs give, frame after frame, what the catalogue gives: last sample each source keeps
    (`source_series`), first source that has one, `scaled`; and the C core agrees."""
    outputs = DashboardTable(defs).outputs()
    needed = {s["name"] for s in DashboardTable(defs).table().to_json()["signals"]}
    frames = random_frames(defs, needed, seed=3, count=6000)
    ref, last = LiveReference(defs, outputs, DASHBOARD_FLOW), {}
    entries = [(key, MEASURE_BY_ID[m] if m else Measure.of("", key, "", "", "", 0, key)) for key, m in KEYS.items()]
    checked = 0
    for i, (ts, can_id, data) in enumerate(frames):
        for name, value in ref.frame(ts, can_id, data):
            for key, measure in entries:
                for j, src in enumerate(measure.sources):
                    if src.signal == name and TripSeries({name: ([ts], [value])}).of_source(src)[0]:
                        last[key, j] = value
        if i % 5 == 0:
            want = []
            for key, measure in entries:
                for j, src in enumerate(measure.sources):
                    value = measure.scaled(src, last[key, j]) if (key, j) in last else math.nan
                    if math.isfinite(value):
                        text = written(value, measure.digits)
                        want += [] if text is None else [(key, text)]
                        break
            assert ref.shown() == want
            checked += len(want)
    assert checked > 10000
    replay_both(replay, tmp_path, defs, outputs, frames, packet_every=5, flow=DASHBOARD_FLOW)


def test_dashboard_keys_are_those_of_values_h(defs):
    header = (ROOT / "medianav" / "src" / "values.h").read_text()
    keys = re.findall(r'X\(\w+, "(\w+)"', header)
    assert [k for k in keys if not k.startswith("link_")] == list(KEYS)
    unpolled = {"rail_kpa", "regen_ok"}  # no source left: the board refuses an output without one
    assert [o.key for o in DashboardTable(defs).outputs()] == [k for k in KEYS if k not in unpolled]


def test_a_key_comes_back_with_its_request(defs):
    """A key without any live source is left out of the table, whatever its kind (measure or raw signal); polled again,
    it is back at its place, and the table is one the board takes either way."""
    raw = (ROOT / "definitions.yaml").read_text(encoding="utf-8")
    again = DefinitionsParser().parse(re.sub(r"(\{name: (?:rail_kpa|regen_ok),.*), poll: false\}", r"\1}", raw))
    assert [o.key for o in DashboardTable(again).outputs()] == list(KEYS)
    assert (
        len(DashboardTable(again).table().to_json()["outputs"])
        == len(DashboardTable(defs).table().to_json()["outputs"]) + 2
    )


ODD = """
signals:
  - {name: s_div,  obd_pid: 0x0B, bytes: 2, formula: "(A - 128) // (B - 3) + (A - 128) % (B - 3)"}
  - {name: s_fdiv, obd_pid: 0x0C, bytes: 2, formula: "(A - 128.5) // (B - 3) - (A * 0.5) % -(B - 7)"}
  - {name: s_neg,  obd_pid: 0x0D, bytes: 2, formula: "-(A * 0) + abs(A - 100) + min(A, 50, B) + max(A * 1.0, 3)"}
  - {name: s_round, obd_pid: 0x0E, bytes: 2, formula: "A / 7 // ((B - 3) / 7)"}
  - {name: s_mod, obd_pid: 0x11, bytes: 2, formula: "(A * 0.5) % (B - 7)"}
  - {name: s_maxtie, obd_pid: 0x12, bytes: 1, formula: "max(A * -1.0, 0)"}
  - {name: s_mintie, obd_pid: 0x13, bytes: 1, formula: "min(A * 1.0, -(A * 1.0))"}
  - {name: s_negint, obd_pid: 0x14, bytes: 1, formula: "-(A * 0)"}
  - {name: s_bits, uds_did: 0x1234, bytes: 3, formula: "(A << 4 | B >> 1) ^ (C & 0x0F) - +A"}
  - {name: s_float_bits, uds_did: 0x1235, bytes: 1, formula: "(A / 2) & 1"}
  - {name: s_zero, uds_did: 0x1236, bytes: 2, formula: "A / (B - 1)"}
  - {name: s_shift, uds_did: 0x1237, bytes: 1, formula: "1 << (A - 1)"}
  - {name: s_big, uds_did: 0x1238, bytes: 1, formula: "A * 1e300 * 1e10"}
  - {name: s_shr, uds_did: 0x1239, bytes: 2, formula: "((A - 128) >> B) + (0 << B)"}
derived:
  - {name: d_sum, formula: "s_div + s_fdiv * 2", unit: x}
  - {name: d_trig, formula: "s_div - b_x", trigger: [b_x], unit: x}
  - {name: d_zero, formula: "s_neg / (s_div - s_div)", unit: x}
broadcast:
  - {name: b_x, can_id: 0x101, bytes: 1, formula: "A - 1", min_period: 0.01}
  - {name: b_y, can_id: 0x101, bytes: 2, formula: "B * 0.25"}
"""


def test_python_semantics_of_the_formulas(replay, tmp_path):
    """Integers against floats, floor division and modulo with signs (29 / 7 // (1 / 7) is 29, not 28), negative
    zero (from a float floor division or modulo, a tie in min and max, never from an int), division by zero, an
    overflowing float: as the NAS decoder does."""
    defs = DefinitionsParser().parse(BASE + ODD)
    names = [e.name for e in defs.all_entries() if e.name != "s_float_bits"]
    outputs = outputs_for(names, digits=3)
    rnd = random.Random(5)
    frames, ts = [], 0.0
    for _ in range(3000):
        ts += rnd.choice((0.0, 0.005, 0.01))
        kind = rnd.randrange(3)
        if kind == 0:
            frames.append((ts, 0x101, bytes(rnd.randrange(256) for _ in range(rnd.choice((1, 2))))))
        elif kind == 1:
            pid = rnd.choice((0x0B, 0x0C, 0x0D, 0x0E, 0x11, 0x12, 0x13, 0x14))
            a, b = rnd.choice((0, 3, 7, 29, 128, 255, rnd.randrange(256))), rnd.choice((0, 1, 3, 4, 7, 9))
            frames.append((ts, 0x7E8, bytes([4, 0x41, pid, a, b])))
        else:
            did = rnd.choice((0x1234, 0x1236, 0x1237, 0x1238, 0x1239))
            data = bytes(rnd.choice((0, 1, 2, 60, 200)) for _ in range(3))
            if did == 0x1237:  # shifts the board can keep exact; 1 << -1 raises ValueError in the NAS decoder
                data = bytes([rnd.choice((1, 2, 30)), 0, 0])
            frames.append((ts, 0x7E8, bytes([6, 0x62, did >> 8, did & 0xFF, *data])))
    replay_both(replay, tmp_path, defs, outputs, frames, packet_every=11)


def test_float_bit_operation_is_refused_by_the_board(replay, tmp_path):
    """Python raises TypeError (the NAS decoder does not catch it); the board counts a formula error."""
    defs = DefinitionsParser().parse(BASE + ODD)
    outputs = outputs_for(["s_float_bits", "s_shift"])
    frames = ["0462123503555555", "0462123700555555", "0462123741555555", "0462123728555555"]
    blocks = run_c(replay, tmp_path, LiveTable.of(defs, outputs).to_text(), [f"f 0x0p+0 7E8 {f}\n" for f in frames])
    # (3 / 2) & 1, 1 << -1 (ValueError), 1 << 64 (no longer exact): refused; 1 << 39 kept
    assert blocks == ["", "", "", "s_shift 0x1p+39\n"]


def test_text_format(defs):
    outputs = [
        Output("speed", 0, (Source("speed_can"),)),
        Output(
            "boost", 2, (Source("boost_rel_bar"), Source("baro_kpa", 0.01, -1, valid=(90, 100.5), skip=(255,))), 1.5
        ),
    ]
    table = LiveTable.of(defs, outputs)
    text = table.to_text()
    lines = text.splitlines()
    assert lines[0] == "dcipher-decode 1" and lines[1] == f"etag {table.etag}" and len(table.to_json()["etag"]) == 16
    assert lines[3] == "signals 4"
    assert lines[4] == "sig baro_kpa 01 33 1 A"
    assert lines[5] == "sig boost_mbar 22 2401 2 A 256 * B +"
    assert lines[6] == "bc speed_can 354 2 0.035 A 256 * B + 0.01 *"
    assert lines[7] == "der boost_rel_bar 2 0 1 #1 1000 / #0 100 / -"
    assert lines[8:] == [
        "out speed 0 - 1 2 1.0 0.0 0 0",
        "out boost 2 1.5 2 3 1.0 0.0 0 0 0 0.01 -1 2 90 100.5 1 255",
        "end 2",
    ]
    assert table.to_json()["outputs"][1]["sources"][1] == {
        "signal": 0,
        "factor": 0.01,
        "offset": -1,
        "valid": [90, 100.5],
        "skip": [255],
    }
    assert LiveTable.of(defs, outputs).to_json()["etag"] == table.to_json()["etag"]
    assert LiveTable.of(defs, outputs[:1]).to_json()["etag"] != table.to_json()["etag"]


def test_rpn():
    assert RpnFormula("-(A + 2.5) * max(B, 1, 2.0)", None).tokens == [
        "A",
        "2.5",
        "+",
        "neg",
        "B",
        "1",
        "2.0",
        "max3",
        "*",
    ]
    assert RpnFormula("+A", None).tokens == ["A"]
    assert RpnFormula("abs(x) - y", {"x": 3, "y": 0}).tokens == ["#3", "abs", "#0", "-"]
    deep = "+".join(f"(A*{i}" for i in range(17)) + ")" * 17
    for text, index, message in [
        ("A ** 2", None, "BinOp"),
        ("x", None, "variable x"),
        ("A", {}, "signal A missing"),
        ("round(A)", None, "round()"),
        ("min(A)", None, "min()"),
        ("1e400", None, "constant inf"),
        (deep, None, "more than 16"),
    ]:
        with pytest.raises(LiveTableError, match=message):
            RpnFormula(text, index)


def test_table_limits(defs):
    speed = Source("speed_can")
    one = [Output("speed", 0, (speed,))]
    cases = [
        ([], "0 outputs"),
        (one * (MAX_OUTPUTS + 1), f"{MAX_OUTPUTS + 1} outputs"),
        ([Output("x", 0, (Source("nope"),))], "unknown signal nope"),
        ([Output("bad key", 0, (speed,))], "key 'bad key'"),
        ([Output("k" * KEY_SIZE, 0, (speed,))], "key"),
        ([Output("x", 7, (speed,))], "7 digits"),
        ([Output("x", 1, ())], "0 sources"),
        ([Output("x", 1, (Source("speed_can", valid=tuple(range(9))),))], "more than 8"),
        ([Output("x", 1, (Source("speed_can", skip=tuple(range(9))),))], "more than 8"),
        ([Output("x", 1, (Source("speed_can", 2**53),))], "not exact"),
        ([Output("x", 1, (Source("speed_can", offset=math.inf),))], "constant inf"),
        ([Output("x", 1, (speed,), cap=math.nan)], "constant nan"),
    ]
    for outputs, message in cases:
        with pytest.raises(LiveTableError, match=message):
            LiveTable.of(defs, outputs)


def test_table_limits_of_the_definitions():
    """One output that pulls more than 160 signals: a derived signal reading them all."""
    many = "\n".join(f"  - {{name: b{i}, can_id: 0x{i + 1:03X}, bytes: 1, formula: A}}" for i in range(161))
    defs = DefinitionsParser().parse(
        BASE
        + "broadcast:\n"
        + many
        + '\nderived:\n  - {name: all, unit: x, trigger: [b0], formula: "'
        + " + ".join(f"b{i}" for i in range(161))
        + '"}\n'
    )
    with pytest.raises(LiveTableError, match="162 signals"):
        LiveTable.of(defs, outputs_for(["all"]))


def test_formulas_the_board_cannot_take():
    long_name = "a" * 24
    cases = [
        (f"broadcast:\n  - {{name: {long_name}, can_id: 0x100, bytes: 1, formula: A}}", long_name, "signal name"),
        (
            "broadcast:\n  - {name: b, can_id: 0x100, bytes: 1, formula: A}\n"
            "derived:\n  - {name: d, unit: x, formula: b + b + b + b + b}",
            "d",
            None,
        ),
    ]
    for body, name, message in cases:
        defs = DefinitionsParser().parse(BASE + body)
        if message is None:
            LiveTable.of(defs, outputs_for([name]))  # one trigger, five uses: taken
        else:
            with pytest.raises(LiveTableError, match=message):
                LiveTable.of(defs, outputs_for([name]))
    triggers = "\n".join(f"  - {{name: b{i}, can_id: 0x10{i}, bytes: 1, formula: A}}" for i in range(5))
    defs = DefinitionsParser().parse(
        BASE + "broadcast:\n" + triggers + "\nderived:\n  - {name: d, unit: x, formula: b0+b1+b2+b3+b4}"
    )
    with pytest.raises(LiveTableError, match="5 triggers"):
        LiveTable.of(defs, outputs_for(["d"]))
    consts = " + ".join(f"A * {i}" for i in range(400))
    defs = DefinitionsParser().parse(
        BASE + f'broadcast:\n  - {{name: b, can_id: 0x100, bytes: 1, formula: "{consts}"}}'
    )
    with pytest.raises(LiveTableError, match="400 constants"):
        LiveTable.of(defs, outputs_for(["b"]))


def test_format_value():
    assert written(0.125, 2) == "0.12"  # an exact tie, to the even digit as printf does
    assert written(-0.04, 1) == "0.0"
    assert written(-0.0, 0) == "0"
    assert written(-1.25, 1) == "-1.2"
    assert written(123456789012.0, 0) is None
    assert written(12345678901.0, 0) == "12345678901"


def test_the_board_reads_no_signal_that_is_no_longer_polled(defs):
    """The board computes the fuel counter's flow as the dashboard does; a source that needs a request not sent
    (`poll: false`) is left out, so that no shown value hangs on one."""
    outputs = {o.key: o for o in DashboardTable(defs).outputs()}
    assert [s.signal for s in outputs["fuel_l100"].sources] == [L100_SIGNAL]
    assert [s.signal for s in outputs["fuel_inj_lh"].sources] == [RATE_SIGNAL]
    assert [s.signal for s in outputs["battery"].sources] == ["battery_bcm"]
    table = DashboardTable(defs).table()
    dead = {s.name for s in defs.signals if not s.poll}
    assert dead >= {"fuel_rate", "battery", "fuel_qty_mg", "rail_kpa", "regen_ok", "intake_temp", "map_kpa"}
    assert [s.signal for s in outputs["boost_rel_bar"].sources] == ["boost_rel_bar"]
    assert [s.signal for s in outputs["intake_temp"].sources] == ["engine_air_temp"]
    assert not {s["name"] for s in table.to_json()["signals"]} & dead
    assert [s["kind"] for s in table.to_json()["signals"][-2:]] == ["rate", "per"]


FLOW_DEFS = """
broadcast:
  - {name: speed, can_id: 0x354, bytes: 1, formula: "A * 0.1", min_period: 0.035}
  - {name: count, can_id: 0x66A, bytes: 1, formula: "A"}
  - {name: other, can_id: 0x100, bytes: 1, formula: "A"}
"""
FLOW = Flow("rate", "per", "count", "speed", 256, 64, 2.0, 0.5, 1.0, 2.0, 0.1, 0.288, 100, 5.0)


def flow_frames(seed, count=8000):
    """Speed and counter frames with the cases of a trip: steady counting, wraps, resets, bursts that fill the rings,
    still counters (fuel cut-off, then the gap), slow speeds, and other frames that move time on."""
    rnd = random.Random(seed)
    ts, counter, speed, frames = 50.0, 0, 120, []
    for _ in range(count):
        mode = rnd.random()
        if mode < 0.02:
            ts += rnd.choice((2.5, 3.0, 0.9))  # a pause: the counter stays still
            frames.append((ts, 0x100, bytes([rnd.randrange(256)])))
            continue
        ts += rnd.choice((0.0, 0.005, 0.01, 0.04, 0.1, 0.1, 0.1))
        if mode < 0.45:
            speed = max(0, min(255, speed + rnd.choice((-9, -1, 0, 1, 1, 9))))
            if rnd.random() < 0.05:
                speed = rnd.choice((0, 30, 50, 60))  # tenths of km/h: about the 5 km/h limit
            frames.append((ts, 0x354, bytes([speed])))
        elif mode < 0.97:
            counter = (counter + rnd.choice((0, 1, 1, 2, 3, 200 if rnd.random() < 0.01 else 1))) % 256
            frames.append((ts, 0x66A, bytes([counter])))
        else:
            for _ in range(70):  # a burst: more steps and speeds than the rings hold
                ts += 0.001
                counter = (counter + 1) % 256
                speed = (speed + 1) % 256
                frames += [(ts, 0x66A, bytes([counter])), (ts + 0.036, 0x354, bytes([speed]))]
            ts += 0.04
    return frames


def test_counter_flow_against_the_reference(replay, tmp_path):
    """Rate and consumption of a counter flow: the C core and LiveFlow agree bit for bit, a consumption with no value
    (NaN) included, and the shown value gives way to `--` on the dashboard."""
    defs = DefinitionsParser().parse(BASE + FLOW_DEFS)
    outputs = [
        Output("lh", 1, (Source("rate", 0.288),)),
        Output("l100", 1, (Source("per"),)),
        Output("speed", 0, (Source("speed"),)),
    ]
    total = 0
    for seed in range(4):
        total += replay_both(replay, tmp_path, defs, outputs, flow_frames(seed), packet_every=3, flow=FLOW)
    assert total > 20000


def test_live_flow_cases():
    f = LiveFlow(FLOW)
    assert f.feed(0.0, [("speed", 50.0), ("count", 0)]) == []
    assert f.feed(0.1, [("count", 1)]) == []  # span 0.1 s: too short
    assert f.feed(0.5, [("count", 5)]) == [("rate", 10.0), ("per", 10.0 * 0.288 * 100 / 50.0)]
    assert f.feed(0.6, [("count", 6)]) == []  # emitted less than a second ago
    assert f.feed(1.5, [("count", 200)]) == [("rate", 6 / 1.5), ("per", 6 / 1.5 * 0.288 * 100 / 50.0)]  # a reset
    assert f.feed(3.4, [("other", 1)]) == []
    rate, per = f.feed(3.6, [("other", 1)])  # still for 2 s, no recent speed: rate 0, no consumption
    assert rate == ("rate", 0.0) and per[0] == "per" and math.isnan(per[1])
    g = LiveFlow(FLOW)
    g.feed(0.0, [("speed", 50.0), ("count", 0)])
    out = g.feed(2.1, [("speed", 50.0)])
    assert out[0] == ("rate", 0.0) and out[1] == ("per", 0.0)  # still for 2 s at 50 km/h: fuel cut off
    assert g.feed(2.2, []) == []  # once per gap
    assert g.feed(2.3, [("count", 1)]) == []  # a new span, 0.1 s old
    slow = LiveFlow(FLOW)
    slow.feed(0.0, [("speed", 4.0), ("count", 0)])
    rate, per = slow.feed(0.5, [("count", 2)])
    assert rate == ("rate", 4.0) and per[0] == "per" and math.isnan(per[1])
    assert FLOW_RING == 64


def test_live_flow_is_the_dashboard_flow_once_the_window_is_full():
    """The NAS dashboard dates a point at the middle of its window and averages the speed around it; the board gives
    the same rate at the end of the window, and the same consumption once the window spans its full length."""
    rnd = random.Random(11)
    ts, counter, rows = 0.0, 0, []
    for _ in range(60000):
        ts += 0.01
        hundredths = round(ts * 100)
        if hundredths % 10 == 0:
            if rnd.random() < 0.003:
                ts += 3.0  # fuel cut-off: the counter stays still
            step = rnd.choice((0, 1, 2, 3))
            if step:  # broadcast signals are sampled on change
                counter = (counter + step) % 256
                rows.append((round(ts, 2), "fuel_counter", counter))
        elif hundredths % 4 == 1:
            rows.append((round(ts, 2), "speed_can", 30 + 20 * math.sin(ts / 7)))
    nas, live = CounterFlow(), LiveFlow(DASHBOARD_FLOW)
    nas_points = [p for ts, name, value in rows for p in nas.feed(ts, name, value)]
    live_points = [(ts, p) for ts, name, value in rows for p in live.feed(ts, [(name, value)])]
    nas_rates = [v for name, _, v in nas_points if name == RATE_SIGNAL]
    live_rates = [v for _, (name, v) in live_points if name == RATE_SIGNAL]
    assert [v for v in nas_rates if v] == [v for v in live_rates if v] and len(live_rates) > 500
    # a window spans its full length 2 s after the start or the end of a cut-off (restarted 0.1 s old)
    since, last, full_from = None, None, {}
    for ts, name, _ in rows:
        if name == "fuel_counter":
            if last is None or ts - last > DASHBOARD_FLOW.gap:
                since = ts if last is None else ts - DASHBOARD_FLOW.restart
            last = ts
            full_from[ts] = ts - since >= DASHBOARD_FLOW.window
    nas_l100 = {round(t + 1.0, 2): v for name, t, v in nas_points if name == L100_SIGNAL}
    full = [(ts, v) for ts, (name, v) in live_points if name == L100_SIGNAL and full_from.get(ts)]
    assert len(full) > 500 and all(nas_l100[round(ts, 2)] == v for ts, v in full)


def test_flow_text_and_limits(defs):
    flow_defs = DefinitionsParser().parse(BASE + FLOW_DEFS)
    table = LiveTable.of(flow_defs, [Output("l100", 1, (Source("per"),))], FLOW)
    assert table.to_text().splitlines()[-4:-2] == [
        "rate rate 1 256 64 2.0 0.5 1.0 2.0 0.1",
        "per per 2 0 0.288 100.0 5.0",
    ]
    assert (
        len(LiveTable.of(flow_defs, [Output("s", 0, (Source("speed"),))], FLOW).to_json()["signals"]) == 1
    )  # flow unused
    fast = DefinitionsParser().parse(BASE + FLOW_DEFS.replace("min_period: 0.035", "min_period: 0.01"))
    cases = [
        (fast, FLOW, f"more than {FLOW_RING} samples"),
        (flow_defs, Flow("rate", "per", "count", "other", 256, 64, 2.0, 0.5, 1.0, 2.0, 0.1, 1, 1, 5), "samples"),
        (flow_defs, Flow("rate", "per", "nope", "speed", 256, 64, 2.0, 0.5, 1.0, 2.0, 0.1, 1, 1, 5), "unknown"),
        (defs, Flow("rate", "per", "fuel_qty_mg", "speed_can", 256, 64, 2, 0.5, 1, 2, 0.1, 1, 1, 5), "broadcast"),
        (flow_defs, Flow("rate", "per", "count", "speed", 256, 256, 2.0, 0.5, 1.0, 2.0, 0.1, 1, 1, 5), "range"),
        (flow_defs, Flow("rate", "p" * 24, "count", "speed", 256, 64, 2.0, 0.5, 1.0, 2.0, 0.1, 1, 1, 5), "name"),
        (flow_defs, Flow("rate", "per", "count", "speed", 256, 64, 2.0, 0.5, 1.0, 2.0, 0.1, math.inf, 1, 5), "inf"),
    ]
    for d, flow, message in cases:
        per = flow.per if "nope" not in flow.counter else flow.rate
        with pytest.raises(LiveTableError, match=message):
            LiveTable.of(d, [Output("x", 1, (Source(per),))], flow)
