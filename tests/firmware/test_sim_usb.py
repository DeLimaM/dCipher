"""The board's USB through the simulated firmware (firmware/test/sim/sim_usb.c): the MediaNav key read by the head unit,
the key's queue full while the recorder goes on, the bridge asked for by the laptop and given back when it leaves.
Decisions only: the USB's timing and the real head unit are seen on the board."""

from __future__ import annotations

import bisect
import importlib.util
import itertools
import re
import struct
from pathlib import Path
from types import ModuleType

from simrun import (
    BOOT_MS,
    ROOT,
    BusFrame,
    archived,
    boots_of,
    delivered,
    fabricated_trip,
    kept,
    local_nas,
    run_net,
    simulate,
    stored_captures,
)

from dcipher.domain.boardtables.live_reference import LiveReference
from dcipher.domain.boardtables.live_table import DASHBOARD_FLOW, dashboard_outputs, dashboard_table
from dcipher.domain.recording import SCREEN_LOG
from dcipher.domain.screen_journal import KEY_USES, screen_journal
from dcipher.infrastructure.definitions import read_definitions

READ = struct.Struct("<Q")
RECORD_SIZE = 1024
READ_MS = 50  # the head unit's period (sim_usb.c)
RECORD_LAG_MS = 100  # a frame reaches the record within a buslink packet, a record period and the tasks' ticks
BRIDGE_VALUE = 0xDC1F  # TU_BRIDGE_VALUE of tripusb.h


def module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def dashboard_trip(defs, seed: int, count: int) -> list[BusFrame]:
    """Frames of the dashboard's signals (tests/domain/test_livetable.py), from BOOT_MS of the board's uptime."""
    needed = {s["name"] for s in dashboard_table(defs).to_json()["signals"]}
    raw = module("livetable_tests", ROOT / "tests" / "domain" / "test_livetable.py").random_frames(
        defs, needed, seed=seed, count=count
    )
    start = raw[0][0]
    return [BusFrame(BOOT_MS + round((ts - start) * 1000), can_id, data) for ts, can_id, data in raw]


def head_unit_reads(path: Path) -> list[tuple[int, int, dict[str, str], dict[str, str]]]:
    """(world ms, record number, values, the board's own values) of each read of values.txt by the head unit."""
    decode = module("values_file", ROOT / "contract" / "values_file.py").decode
    data = path.read_bytes()
    size = READ.size + RECORD_SIZE
    assert len(data) % size == 0
    reads = []
    for at in range(0, len(data), size):
        (ms,) = READ.unpack_from(data, at)
        seq, values = decode(data[at + READ.size : at + size])
        board = {k: values.pop(k) for k in list(values) if k.startswith("link_")}
        reads.append((ms, seq, values, board))
    return reads


def nas_values(defs, frames: list[BusFrame]) -> list[tuple[int, dict[str, str]]]:
    """What the NAS's decoder shows after each frame (a packet to the key may end within a millisecond)."""
    ref = LiveReference(defs, dashboard_outputs(defs), DASHBOARD_FLOW)
    states: list[tuple[int, dict[str, str]]] = []
    for f in frames:
        ref.frame(f.t_ms / 1000, f.can_id, f.data)
        states.append((f.t_ms, dict(ref.shown())))
    return states


def test_the_head_unit_reads_the_nas_values_and_holds_off_upload_and_sleep(sim_trip, tmp_path):
    defs = read_definitions(ROOT / "definitions.yaml")
    frames = dashboard_trip(defs, seed=5, count=3000)
    off_ms = frames[-1].t_ms + 400_000  # on longer than the 5 min of silence after which the board would sleep
    reads_file = tmp_path / "reads.bin"
    with local_nas(tmp_path / "nas") as nas:
        run = run_net(
            sim_trip,
            tmp_path / "board",
            frames,
            nas,
            options=["--head-unit", f"0.5:{off_ms / 1000:g}", "--reads", str(reads_file)],
        )
    c = run.counters
    assert c["end"] == "asleep" and c["mounts"] == "1" and c["last_error"] == ""
    # every frame reached the key, decoded: nothing lost on the way
    assert c["key_frames"] == c["delivered"] == str(len(frames)) and c["key_lost_packets"] == "0"
    # while the head unit uses the key, the board neither uploads nor sleeps; it does both once it is off
    assert int(c["first_scan_ms"]) >= off_ms and int(c["first_request_ms"]) >= off_ms
    assert float(c["asleep_s"]) * 1000 >= off_ms
    assert int(c["uploads_ok"]) > 0 and c["uploads_failed"] == "0" and run.trips
    # the head unit read values.txt every 50 ms while on; each record shows what the NAS's decoder showed a moment
    # before, and the last one, after the trip, all of it
    reads = head_unit_reads(reads_file)
    assert int(c["head_unit_reads"]) == len(reads) == -(-(off_ms - 500) // READ_MS)  # from 0.5 s, until off
    assert all(b[0] - a[0] == READ_MS and b[1] >= a[1] for a, b in itertools.pairwise(reads))
    states = nas_values(defs, frames)
    times = [t for t, _ in states]
    for at, _, values, _ in reads:
        first = bisect.bisect_left(times, at - RECORD_LAG_MS)
        candidates = [shown for _, shown in states[max(first - 1, 0) : bisect.bisect_right(times, at)]]
        assert values in candidates or (first == 0 and values == {})
    assert reads[-1][2] == states[-1][1]
    # the board's own state: the simulator's readings once two were made, the image's version, the table's
    assert "link_cpu0" not in reads[0][3] and int(reads[0][3]["link_uptime_min"]) == 0
    board = reads[-1][3]
    assert (board["link_cpu0"], board["link_cpu1"]) == ("40", "60") and int(board["link_ram_kb"]) > 0
    table = dashboard_table(defs)
    assert c["version"].startswith(board["link_firmware"]) and board["link_table"] == table.version.replace("-", "")
    assert int(board["link_uptime_min"]) == times[-1] // 60_000 and int(board["link_age_ms"]) <= RECORD_LAG_MS


def test_a_record_holds_frames_a_few_hundredths_of_a_second_old(sim_trip, tmp_path):
    """The bus at the car's rate (1,330 frames a second), engine speed every 10 ms: age of the
    oldest frame of the last packet when each record is written."""
    engine = [
        BusFrame(BOOT_MS + ms, 0x186, struct.pack(">HHHBB", 6400 + 8 * (ms // 10 % 1000), 0, 0, 0, 0))
        for ms in range(0, 20_000, 10)
    ]
    others = [BusFrame(BOOT_MS + i * 100 // 123, 0x700 + i % 40, bytes(8)) for i in range(24_600)]
    frames = sorted(engine + others, key=lambda f: f.t_ms)
    reads_file = tmp_path / "reads.bin"
    with local_nas(tmp_path / "nas") as nas:
        options = ["--head-unit", "0.5:30", "--reads", str(reads_file)]
        c = run_net(sim_trip, tmp_path / "board", frames, nas, options=options).counters
    assert c["key_frames"] == str(len(frames)) and c["key_lost_packets"] == "0" and c["rx_dropped"] == "0"
    ages = [int(board["link_age_ms"]) for at, _, _, board in head_unit_reads(reads_file) if 5_000 < at < 15_000]
    assert len(ages) == 199 and max(ages) <= 50 and sum(ages) / len(ages) < 45


def screen_run(sim_trip: Path, tmp_path: Path, log: bytes, *head_unit: str) -> list:
    """The captures of the fabricated trip (40 s, 15 s of silence, 25 s), the screen writing `log` on the key."""
    (tmp_path / "screen.log").write_bytes(log)
    out = tmp_path / "out"
    out.mkdir()
    options = ["--out", str(out), "--screen-log", str(tmp_path / "screen.log")]
    for window in head_unit:
        options += ["--head-unit", window]
    simulate(sim_trip, tmp_path / "board", fabricated_trip(), options)
    return stored_captures(out, tmp_path / "nas")[0]


def test_the_log_of_the_screen_and_its_use_of_the_key_are_in_the_capture(sim_trip, tmp_path):
    lines = [f"{i * 100} line {i} {'x' * (i % 90)}" for i in range(300)]
    log = "".join(line + "\r\n" for line in lines).encode()
    captures = screen_run(sim_trip, tmp_path, log, "0.5:35")  # the head unit goes off during the first capture
    notes = list(screen_journal(captures[0].events))
    assert [n.text for n in notes if not n.by_board] == lines  # 100 ms a line: all written by 31 s
    written = [n.ms for n in notes if not n.by_board][BOOT_MS // 100 :]  # the first ones precede the first frame
    assert all(50 <= b - a <= 150 for a, b in itertools.pairwise(written))  # each one dated as it was written
    assert [n.text for n in notes if n.by_board] == [KEY_USES[code] for code in (1, 5, 3, 6)]
    assert not list(screen_journal(captures[1].events))


def test_the_head_unit_goes_off_and_on_again_during_a_capture(sim_trip, tmp_path):
    """The driver stops and starts again at once: the key is enumerated again, and read as before."""
    log = "".join(f"{i * 100} line {i}\r\n" for i in range(280)).encode()
    captures = screen_run(sim_trip, tmp_path, log, "0.5:12", "18:36")
    notes = list(screen_journal(captures[0].events))
    uses = [KEY_USES[code] for code in (1, 5, 3, 6)]
    assert [n.text for n in notes if n.by_board] == uses + uses
    assert len([n for n in notes if not n.by_board]) == 280


def test_what_the_screen_writes_while_nothing_is_recorded_waits_for_the_next_capture(sim_trip, tmp_path):
    log = "".join(f"{i * 100} line {i} {'y' * 60}\r\n" for i in range(780)).encode()  # 78 s
    captures = screen_run(sim_trip, tmp_path, log, "0.5:90")
    pieces = [b"".join(bytes.fromhex(e.detail) for e in c.events if e.kind == SCREEN_LOG) for c in captures]
    assert b"".join(pieces) == log and all(pieces)


def test_a_full_key_queue_loses_packets_for_the_key_alone(sim_trip, tmp_path):
    frames = fabricated_trip()
    with local_nas(tmp_path / "nas") as nas:
        run = run_net(sim_trip, tmp_path / "board", frames, nas, options=["--stall", "link:10:15"])
    c = run.counters
    # the key's task got no CPU for 5 s: its queue filled, the recorder never waited for it
    assert int(c["key_queue_full"]) > 0 and c["key_lost_packets"] == c["key_queue_full"]
    assert int(c["key_frames"]) < int(c["recorded"])
    assert c["rx_dropped"] == "0" and c["archive_lost"] == "0" and c["last_error"] == ""
    assert archived(run.trips, run.boots) == kept(frames)
    # the losses reach the NAS with the board status
    assert run.device is not None and run.device["key"]["queue_full"] == int(c["key_queue_full"])


def bridge_session(
    sim_trip: Path, tmp_path: Path, value: int, out_s: int = 40
) -> tuple[list[BusFrame], list[dict[str, str]], Path]:
    """The laptop plugged in from 20 s to `out_s` of the fabricated trip, asking for the bridge with `value`; on the
    bridge, it opens the bus, sends one request the guard allows and one it refuses, then closes it."""
    frames = fabricated_trip()
    work = tmp_path / "board"
    out = tmp_path / "out"
    out.mkdir(parents=True)
    lines = [
        "22:S6",
        "22.1:O",
        "23:t7DF802010D5555555555",  # OBD mode 01, PID 0D: allowed
        "24:t7E08032EF19000000000",  # UDS 0x2E, writing a DID: refused
        "30:C",
    ]
    options = ["--out", str(out), "--laptop", f"20:{out_s}:{value:X}", "--serial", str(tmp_path / "serial.txt")]
    options += ["--tx-log", str(tmp_path / "tx.txt")]
    for line in lines:
        options += ["--slcan", line]
    boots = boots_of(simulate(sim_trip, work, frames, options))
    return frames, boots, tmp_path


def test_the_bridge_asked_by_the_laptop_then_given_back_when_it_leaves(sim_trip, tmp_path):
    frames, boots, work = bridge_session(sim_trip, tmp_path, BRIDGE_VALUE)
    key, bridge, back = boots
    # the request is acknowledged: the capture closes, the board restarts into the bridge, then back into the key
    assert (key["end"], bridge["end"], back["end"]) == ("restart", "restart", "asleep")
    assert key["vendor_acked"] == "1" and key["usb_key"] == "1" and key["bridge"] == "0"
    assert bridge["bridge"] == "1" and bridge["usb_key"] == "0" and bridge["recorded"] == "0"
    assert back["usb_key"] == "1" and back["bridge"] == "0" and int(back["world_ms"]) >= 40_000
    # on the bridge, the bus reaches the laptop and the guard holds: the allowed request goes out, the write never
    answers = (work / "serial.txt").read_bytes().split(b"\r")
    received = [a for a in answers if a.startswith(b"t")]
    assert len(received) >= int(bridge["delivered"]) - 1 and b"t18683200000000000000" in received
    assert b"z" in answers and any(a.startswith(b"\a") for a in answers)
    assert (work / "tx.txt").read_text().split() == ["23000", "7DF", "02010D5555555555"]
    assert bridge["transmitted"] == "1"
    # what the recorder took in before and after the bridge reaches the NAS's archive store, frame for frame
    trips, _ = stored_captures(work / "out", work / "nas")
    recorded = archived(trips, [key, back])
    assert len(recorded) == int(key["recorded"]) + int(back["recorded"])
    assert set(recorded) <= set(kept(delivered(frames, [key, back])))
    assert not set(recorded) & set(kept(delivered(frames, [bridge])))  # the bridge records nothing


def service_session(sim_trip: Path, work: Path) -> list[str]:
    """What the board answers to the service commands on the bridge, with a capture already in the archive."""
    (work / "out").mkdir(parents=True)
    options = ["--out", str(work / "out"), "--laptop", f"20:40:{BRIDGE_VALUE:X}", "--serial", str(work / "serial.txt")]
    for at, line in enumerate(["XI", "XD", "XV", "XO", "XZ", "XT"], 23):
        options += ["--slcan", f"{at}:{line}"]
    simulate(sim_trip, work / "board", fabricated_trip(), options)
    return [a.decode() for a in (work / "serial.txt").read_bytes().split(b"\r") if a.startswith(b"X")]


def test_the_board_answers_what_the_laptop_asks_of_it_on_the_bridge(sim_trip, tmp_path):
    """docs/protocols/usb-service.md."""
    answers = service_session(sim_trip, tmp_path)
    firmware, plan, store, waiting, *_ = answers[0].removeprefix("XI ").split()
    assert (firmware, plan, store) == ("sim", read_definitions(ROOT / "definitions.yaml").version, "sd")
    assert int(waiting) > 0
    assert answers[1].startswith("XD ready 0 64 ") and re.match(r"XV \d+ \w+ last", answers[2])
    assert [line.split()[0] for line in answers[3:]] == ["XO", "XE", "XE"]


def test_a_wrong_request_is_stalled_and_the_board_goes_on_recording(sim_trip, tmp_path):
    out_s = 500  # past the 5 min of silence after the trip (81 s) after which the board would sleep
    frames, boots, work = bridge_session(sim_trip, tmp_path, 0x1234, out_s)
    (only,) = boots
    assert only["end"] == "asleep" and only["vendor_stalled"] == "1" and only["vendor_acked"] == "0"
    assert only["bridge"] == "0" and only["serial_in"] == "0" and only["transmitted"] == "0"
    assert only["recorded"] == str(len(kept(frames)))
    # the laptop held the key in use until it left: the board slept after that
    assert float(only["asleep_s"]) >= out_s
    assert not (work / "tx.txt").exists() or (work / "tx.txt").read_text() == ""
