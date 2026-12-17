"""medianav/key/core/keylive.c: the MediaNav key decodes the raw bus it receives from the WiCAN into the records
dash.exe reads. Frames go through the recorder's sender, the key's queue and receiver (host/keylive_replay.c); the
frames the key got, decoded by the NAS decoder (LiveReference, with the same millisecond times), give the same values
in every record, written the same way."""

import importlib.util
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from dcipher.domain.boardtables.dashboard_table import DASHBOARD_FLOW, DashboardTable
from dcipher.domain.boardtables.live_reference import LiveReference
from dcipher.infrastructure.definitions.definitions_file import DefinitionsFile

ROOT = Path(__file__).resolve().parents[2]
KEY = ROOT / "medianav" / "key"
FIRMWARE = ROOT / "firmware" / "components"
CC = shutil.which("gcc") or shutil.which("clang")

pytestmark = pytest.mark.skipif(CC is None, reason="no C compiler")


def livetable_tests():
    spec = importlib.util.spec_from_file_location("livetable_tests", ROOT / "tests" / "domain" / "test_livetable.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def replay(tmp_path_factory):
    work = tmp_path_factory.mktemp("keylive")
    program = work / "keylive_replay"
    sources = [
        KEY / "core" / "keylive.c",
        KEY / "core" / "record.c",
        KEY / "host" / "keylive_replay.c",
        FIRMWARE / "livecore" / "livecore.c",
        FIRMWARE / "buslink" / "buslink.c",
    ]
    includes = [KEY / "core", FIRMWARE / "livecore" / "include", FIRMWARE / "buslink" / "include"]
    flags = ["-std=c11", "-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-ffp-contract=off", "-g"]
    command = [CC, *flags, "-Wall", "-Wextra", "-Werror", *(f"-I{i}" for i in includes), *map(str, sources)]
    subprocess.run([*command, "-o", str(program), "-lm"], check=True)
    table = work / "table.txt"
    defs = DefinitionsFile(ROOT / "definitions.yaml").read()
    table.write_text(DashboardTable(defs).table().to_text())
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
    """Commands for random frames of the dashboard's signals, the board's tick and the key's record every 100 ms, and
    a packet the key's queue could not take now and then; with the frames, by number."""
    rnd = random.Random(seed)
    needed = {s["name"] for s in DashboardTable(defs).table().to_json()["signals"]}
    frames = livetable_tests().random_frames(defs, needed, seed=seed, count=count)
    commands, sent = [], []
    start = round(frames[0][0] * 1000)
    tick = 1000
    for ts, can_id, data in frames:
        ms = round(ts * 1000) - start + 1000  # the board's uptime
        while tick + 100 <= ms:
            tick += 100
            commands.append(f"t {tick}\n")
        if rnd.random() < 0.002:
            commands.append("x\n")
        commands.append(f"f {ms} {can_id:X} {data.hex()}\n")
        sent.append((ms, can_id, data))
    commands += [f"t {tick + 100 * k}\n" for k in range(1, 4)]
    return commands, sent


def test_records_are_the_nas_values(replay):
    _, _, defs = replay
    commands, sent = drive(defs, seed=11, count=12000)
    ref = LiveReference(defs, DashboardTable(defs).outputs(), DASHBOARD_FLOW)
    decoded, lost, next_first, records, last_seq, last, arrived = 0, 0, 0, 0, 0, [], None
    for command, lines in zip(commands, run(replay, commands), strict=True):
        words = command.split()
        now = int(words[1]) if words[0] in "ft" else None
        record = []
        for line in lines:
            kind, rest = line.split(" ", 1)
            if kind == "d":
                first, n = map(int, rest.split())
                lost += first - next_first
                next_first = first + n
                for ms, can_id, data in sent[first : first + n]:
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
        assert values == ([f"{k} {v}" for k, v in ref.shown()] if arrived is not None else [])
        assert link in (["link_fps", "link_drops"], ["link_fps", "link_age_ms", "link_drops"])
        if "link_age_ms" in link:
            assert record[-2] == f"link_age_ms {now - arrived}"  # since the last frames reached the key
        records += 1
        last = record
    # every frame is decoded but those of a packet the queue could not take, counted as lost
    assert lost > 0 and decoded + lost == len(sent) and records > 2000
    assert last[-1].startswith("link_drops ") and int(last[-1].split()[1]) > 0  # lost packets are counted


def test_a_silent_bus_leaves_the_record_as_it_is(replay):
    commands = ["t 100\n", "f 150 7E8 0562242C0FA05555\n", "t 200\n", "f 260 7E8 0562242C10045555\n", "t 300\n"]
    commands += [f"t {ms}\n" for ms in range(400, 3000, 100)]
    blocks = run(replay, commands)
    records = [[line[2:] for line in block if line.startswith("r ")] for block in blocks]
    # the first record, then the packet of both frames, handed over 100 ms after the first
    assert records[0] == ["DCV1 1", "link_fps 0", "link_drops 0"]
    written = [r for r in records if r]
    assert [r[0] for r in written] == ["DCV1 1", "DCV1 2"]
    assert written[1][1] == "soot_g 41.00"
    assert all(not r for r in records[5:])  # nothing new: dash.exe turns stale by itself
