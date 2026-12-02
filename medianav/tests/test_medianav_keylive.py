"""medianav/waveshare/core/keylive.c: the MediaNav key decodes the raw bus it receives from the WiCAN into the records
dash.exe reads. Frames go through the WiCAN's sender, the radio and the key's receiver (host/keylive_replay.c); the
frames the key got, decoded by the NAS decoder (LiveReference, with the same millisecond times), give the same values
in every record, written the same way."""

import importlib.util
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from dcipher.core.definitions import load
from dcipher.core.livetable import LiveReference, live_table, live_table_text
from dcipher.viewer.livekeys import dashboard_outputs

ROOT = Path(__file__).resolve().parents[2]
WAVESHARE = ROOT / "medianav" / "waveshare"
FIRMWARE = ROOT / "firmware" / "components"
CC = shutil.which("gcc") or shutil.which("clang")

pytestmark = pytest.mark.skipif(CC is None, reason="no C compiler")


def livetable_tests():
    spec = importlib.util.spec_from_file_location("livetable_tests", ROOT / "tests" / "core" / "test_livetable.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def replay(tmp_path_factory):
    work = tmp_path_factory.mktemp("keylive")
    program = work / "keylive_replay"
    sources = [
        WAVESHARE / "core" / "keylive.c",
        WAVESHARE / "core" / "record.c",
        WAVESHARE / "host" / "keylive_replay.c",
        FIRMWARE / "livecore" / "livecore.c",
        FIRMWARE / "buslink" / "buslink.c",
    ]
    includes = [WAVESHARE / "core", FIRMWARE / "livecore" / "include", FIRMWARE / "buslink" / "include"]
    flags = ["-std=c11", "-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-ffp-contract=off", "-g"]
    command = [CC, *flags, "-Wall", "-Wextra", "-Werror", *(f"-I{i}" for i in includes), *map(str, sources)]
    subprocess.run([*command, "-o", str(program), "-lm"], check=True)
    table = work / "table.txt"
    defs = load(ROOT / "definitions.yaml")
    table.write_text(live_table_text(live_table(defs, dashboard_outputs())))
    return program, table, defs


def run(replay, commands):
    program, table, _ = replay
    result = subprocess.run(
        [str(program), str(table)], input="".join(commands), capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr
    blocks = result.stdout.split(".\n")
    assert blocks[-1] == "" and len(blocks) == len(commands) + 1
    return [block.splitlines() for block in blocks[:-1]]


def drive(defs, seed, count):
    """Commands for random frames of the dashboard's signals, the WiCAN's tick and the key's record every 100 ms, a
    lost packet now and then, and one restart of the WiCAN; with the frames of each boot, by number."""
    rnd = random.Random(seed)
    outputs = dashboard_outputs()
    needed = {s["name"] for s in live_table(defs, outputs)["signals"]}
    frames = livetable_tests().random_frames(defs, needed, seed=seed, count=count)
    commands, by_boot = [], {1: []}
    boot, start = 1, round(frames[0][0] * 1000)
    tick = 1000
    for i, (ts, can_id, data) in enumerate(frames):
        ms = round(ts * 1000) - start + 1000  # the WiCAN's uptime
        while tick + 100 <= ms:
            tick += 100
            commands.append(f"t {tick}\n")
        if i == count // 2:
            boot += 1
            by_boot[boot] = []
            commands.append(f"b {boot} {ms}\n")
        if rnd.random() < 0.002:
            commands.append("x\n")
        commands.append(f"f {ms} {can_id:X} {data.hex()}\n")
        by_boot[boot].append((ms, can_id, data))
    commands += [f"t {tick + 100 * k}\n" for k in range(1, 4)]
    return commands, by_boot


def test_records_are_the_nas_values(replay):
    _, _, defs = replay
    commands, by_boot = drive(defs, seed=11, count=12000)
    outputs = dashboard_outputs()
    ref, boot, decoded, records, last_seq, last = None, None, 0, 0, 0, []
    for command, lines in zip(commands, run(replay, commands), strict=True):
        words = command.split()
        now = int(words[2 if words[0] == "b" else 1]) if words[0] in "ftb" else None
        record = []
        for line in lines:
            kind, rest = line.split(" ", 1)
            if kind == "d":
                b, first, n = map(int, rest.split())
                if b != boot:  # the key forgets everything at a new boot of the WiCAN
                    ref, boot = LiveReference(defs, outputs), b
                for ms, can_id, data in by_boot[b][first : first + n]:
                    ref.frame(ms / 1000, can_id, data)
                decoded += n
                arrived = now
            else:
                record.append(rest)
        if not record:
            continue
        seq = int(record[0].split()[1])
        assert record[0] == f"DCV1 {seq}" and seq == last_seq + 1
        last_seq = seq
        values = [line for line in record[1:] if not line.startswith("link_")]
        link = [line.split()[0] for line in record[1:] if line.startswith("link_")]
        assert values == ([f"{k} {v}" for k, v in ref.shown()] if ref else [])
        assert link in (["link_fps", "link_drops"], ["link_fps", "link_age_ms", "link_drops"])
        if "link_age_ms" in link:
            assert record[-2] == f"link_age_ms {now - arrived}"  # since the last frames reached the key
        records += 1
        last = record
    sent = sum(len(f) for f in by_boot.values())
    # frames before the key's first acknowledgement are not sent, nor those of a lost packet
    assert decoded > 0.9 * sent and records > 2000
    assert last[-1].startswith("link_drops ") and int(last[-1].split()[1]) > 0  # lost packets are counted


def test_a_silent_bus_leaves_the_record_as_it_is(replay):
    commands = ["t 100\n", "f 150 7E8 03410F5055555555\n", "t 200\n", "f 260 7E8 03410F5155555555\n", "t 300\n"]
    commands += [f"t {ms}\n" for ms in range(400, 3000, 100)]
    blocks = run(replay, commands)
    records = [[line[2:] for line in block if line.startswith("r ")] for block in blocks]
    # the first record, then the probe gets the key's acknowledgement: from then on, each packet arrives
    assert records[0] == ["DCV1 1", "link_fps 0", "link_drops 0"]
    written = [r for r in records if r]
    assert [r[0] for r in written] == ["DCV1 1", "DCV1 2"]
    assert written[1][1] == "intake_temp 41"
    assert all(not r for r in records[5:])  # nothing new: dash.exe turns stale by itself
