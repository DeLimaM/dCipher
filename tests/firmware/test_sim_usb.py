"""The board's USB through the simulated firmware (firmware/test/sim/sim_usb.c): the MediaNav key read by the head unit,
the key's queue full while the recorder goes on, the bridge asked for by the laptop and given back when it leaves.
Decisions only: the USB's timing and the real head unit are seen on the board."""

from __future__ import annotations

import bisect
import importlib.util
import itertools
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

from dcipher.domain.boardtables.dashboard_table import DASHBOARD_FLOW, DashboardTable
from dcipher.domain.boardtables.live_reference import LiveReference
from dcipher.infrastructure.definitions.definitions_file import DefinitionsFile

READ = struct.Struct("<Q")
RECORD_SIZE = 1024
READ_MS = 100  # the head unit's period (sim_usb.c)
RECORD_LAG_MS = 300  # a frame reaches the record within a buslink packet and a record period
BRIDGE_VALUE = 0xDC1F  # TU_BRIDGE_VALUE of tripusb.h


def module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def dashboard_trip(defs, seed: int, count: int) -> list[BusFrame]:
    """Frames of the dashboard's signals (tests/domain/test_livetable.py), from BOOT_MS of the board's uptime."""
    needed = {s["name"] for s in DashboardTable(defs).table().to_json()["signals"]}
    raw = module("livetable_tests", ROOT / "tests" / "domain" / "test_livetable.py").random_frames(
        defs, needed, seed=seed, count=count
    )
    start = raw[0][0]
    return [BusFrame(BOOT_MS + round((ts - start) * 1000), can_id, data) for ts, can_id, data in raw]


def head_unit_reads(path: Path) -> list[tuple[int, int, dict[str, str]]]:
    """(world ms, record number, values) of each read of values.txt by the head unit."""
    decode = module("values_file", ROOT / "medianav" / "tools" / "values_file.py").decode
    data = path.read_bytes()
    size = READ.size + RECORD_SIZE
    assert len(data) % size == 0
    reads = []
    for at in range(0, len(data), size):
        (ms,) = READ.unpack_from(data, at)
        seq, values = decode(data[at + READ.size : at + size])
        reads.append((ms, seq, {k: v for k, v in values.items() if not k.startswith("link_")}))
    return reads


def nas_values(defs, frames: list[BusFrame]) -> list[tuple[int, dict[str, str]]]:
    """What the NAS's decoder shows after each frame (a packet to the key may end within a millisecond)."""
    ref = LiveReference(defs, DashboardTable(defs).outputs(), DASHBOARD_FLOW)
    states: list[tuple[int, dict[str, str]]] = []
    for f in frames:
        ref.frame(f.t_ms / 1000, f.can_id, f.data)
        states.append((f.t_ms, dict(ref.shown())))
    return states


def test_the_head_unit_reads_the_nas_values_and_holds_off_upload_and_sleep(sim_trip, tmp_path):
    defs = DefinitionsFile(ROOT / "definitions.yaml").read()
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
    # the head unit read values.txt every 100 ms while on; each record shows what the NAS's decoder showed a moment
    # before, and the last one, after the trip, all of it
    reads = head_unit_reads(reads_file)
    assert int(c["head_unit_reads"]) == len(reads) == -(-(off_ms - 500) // READ_MS)  # from 0.5 s, until off
    assert all(b[0] - a[0] == READ_MS and b[1] >= a[1] for a, b in itertools.pairwise(reads))
    states = nas_values(defs, frames)
    times = [t for t, _ in states]
    for at, _, values in reads:
        first = bisect.bisect_left(times, at - RECORD_LAG_MS)
        candidates = [shown for _, shown in states[max(first - 1, 0) : bisect.bisect_right(times, at)]]
        assert values in candidates or (first == 0 and values == {})
    assert reads[-1][2] == states[-1][1]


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
