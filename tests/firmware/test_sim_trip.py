"""A trip replayed through the recorder of firmware/main, unchanged, built for the host (firmware/test/sim), then read
back by the NAS code: every frame the board must keep arrives, in order, at its time, in the right capture.

The simulation is built once per session (make, about ten seconds the first time). Real captures are replayed too
when DCIPHER_SIM_TRIPS names a folder of NAS trip files (default: the key's reference folder in the cache).
"""

from __future__ import annotations

import importlib.util
import os
import random
import shlex
import struct
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

import pytest

from dcipher.core.archive import ArchiveStore
from dcipher.core.tripfile import Trip, parse_trip

ROOT = Path(__file__).resolve().parents[2]
SIM = ROOT / "firmware" / "test" / "sim"
BUILD = Path.home() / ".cache" / "voiture-ecu" / "firmware-sim"
REAL_TRIPS = Path(os.environ.get("DCIPHER_SIM_TRIPS", BUILD.parent / "wican-key-reference" / "trips"))
RECORD = struct.Struct("<IIBB8s")
EXT, RTR = 1, 2
BOOT_MS = 1000  # first frame after the board's boot
UNIX_AT_BOOT = 1_765_000_000_000
TIMEOUT_S = 600
# Share of firmware/main the simulation runs, every file counted (sim_coverage.py): measured, then the floor.
MIN_MAIN_SHARE = 18.0


@dataclass(frozen=True)
class BusFrame:
    """One frame on the bus, at `t_ms` of the board's uptime."""

    t_ms: int
    can_id: int
    data: bytes
    flags: int = 0


@dataclass
class Run:
    """One run of sim_trip: its counters and the captures the NAS rebuilt from the archive."""

    counters: dict[str, str]
    status: str  # the archive's part of the board status, as the NAS receives it
    trips: list[Trip]
    chunks: list[bytes]


@pytest.fixture(scope="session")
def sim_trip() -> Path:
    subprocess.run(["make", "-s", "-C", str(SIM)], check=True, timeout=TIMEOUT_S)
    for stale in (BUILD / "main").glob("*.gcda"):
        stale.unlink()  # coverage counts this session's runs only
    return BUILD / "sim_trip"


def write_replay(path: Path, frames: list[BusFrame]) -> None:
    path.write_bytes(
        b"".join(RECORD.pack(f.t_ms, f.can_id, f.flags, len(f.data), f.data.ljust(8, b"\0")) for f in frames)
    )


def run_trip(sim: Path, work: Path, frames: list[BusFrame], *, sd: bool = True, time_ms: int = 0) -> Run:
    work.mkdir(parents=True)
    out = work / "out"
    out.mkdir()
    write_replay(work / "replay.bin", frames)
    command = [str(sim), "--replay", str(work / "replay.bin"), "--out", str(out), "--flash", str(work / "flash.img")]
    if sd:
        command += ["--sd", str(work / "sd.img"), "--sd-mb", "64"]
    if time_ms:
        command += ["--time-ms", str(time_ms)]
    done = subprocess.run(command, capture_output=True, text=True, timeout=TIMEOUT_S, check=False)
    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    counters = dict(word.split("=", 1) for word in shlex.split(lines[0]))
    store = ArchiveStore(work / "nas")
    chunks = []
    for chunk in sorted(out.glob("*.bin")):
        card, first = chunk.stem.split("-")
        chunks.append(chunk.read_bytes())
        result = store.receive(card, int(first), chunks[-1])
        assert result.gaps == 0 and result.duplicate == 0
    trips = [parse_trip(p.read_bytes()) for p in sorted((work / "nas").glob("*/*.bin"))]
    return Run(counters, lines[1], trips, chunks)


def kept(frames: list[BusFrame]) -> list[tuple[int, int, bytes]]:
    """What the board must archive: standard data frames, as they came."""
    return [(f.t_ms, f.can_id, f.data) for f in frames if not f.flags]


def archived(trips: list[Trip]) -> list[tuple[int, int, bytes]]:
    return [(t.start_uptime_ms + f.ms, f.can_id, f.data) for t in trips for f in t.frames]


def fabricated_trip() -> list[BusFrame]:
    """Two captures 15 s apart (more than the 10 s of silence that closes one), each of several sectors: engine speed,
    frames of 0 to 8 bytes, bursts in the same millisecond, an extended and a remote frame the board must leave out."""
    rng = random.Random(7)
    frames: list[BusFrame] = []
    for start, length_ms in ((BOOT_MS, 40_000), (BOOT_MS + 55_000, 25_000)):
        for t in range(start, start + length_ms, 7):
            frames.append(BusFrame(t, 0x186, (1600 * 8).to_bytes(2, "big") + bytes(6)))
            for _ in range(rng.randrange(0, 4)):  # same millisecond
                size = rng.randrange(0, 9)
                frames.append(BusFrame(t, rng.randrange(0x100, 0x7FF), rng.randbytes(size)))
        frames.append(BusFrame(start + 500, 0x18DAF110, bytes(8), EXT))
        frames.append(BusFrame(start + 600, 0x7E8, b"", RTR))
    return sorted(frames, key=lambda f: f.t_ms)  # stable: a burst keeps its order


def test_fabricated_trip_reaches_the_nas_frame_for_frame(sim_trip, tmp_path):
    frames = fabricated_trip()
    run = run_trip(sim_trip, tmp_path / "sd", frames, time_ms=UNIX_AT_BOOT)
    c = run.counters
    assert (c["delivered"], c["missed"], c["captures"], c["rx_dropped"], c["archive_lost"]) == (
        str(len(frames)),
        "0",
        "2",
        "0",
        "0",
    )
    assert int(c["chunks"]) > 1  # several uploads' worth
    assert c["transceiver"] == "0" and c["wifi_stops"] == "1"  # bus released, Wi-Fi off: asleep
    assert len(run.trips) == 2
    assert archived(run.trips) == kept(frames)
    assert all(t.mode == "listen" and t.firmware == "sim" and not t.truncated for t in run.trips)
    # The time the NAS gave, one anchor per capture: each start dated to the millisecond.
    assert [t.anchored_start for t in run.trips] == [(UNIX_AT_BOOT + t.start_uptime_ms) / 1000 for t in run.trips]
    assert all([e.kind for e in t.events] == ["time_anchor"] for t in run.trips)


def test_same_trip_same_bytes(sim_trip, tmp_path):
    """The simulation is deterministic: the same trip gives the same archive, byte for byte."""
    frames = fabricated_trip()[:3000]
    first = run_trip(sim_trip, tmp_path / "a", frames)
    second = run_trip(sim_trip, tmp_path / "b", frames)
    assert first.chunks == second.chunks and first.counters == second.counters and first.status == second.status


def test_without_microsd_the_internal_flash_records(sim_trip, tmp_path):
    frames = fabricated_trip()[:3000]
    run = run_trip(sim_trip, tmp_path / "flash", frames, sd=False)
    assert archived(run.trips) == kept(frames)
    assert '"store":"flash"' in run.status and '"sd":"absent"' in run.status


def real_trips() -> list[Path]:
    return sorted(REAL_TRIPS.glob("*.bin")) if REAL_TRIPS.is_dir() else []


@pytest.mark.parametrize("trip_file", real_trips() or [None], ids=lambda p: p.stem if p else "absent")
def test_real_capture_reaches_the_nas_frame_for_frame(sim_trip, tmp_path, trip_file):
    if trip_file is None:
        pytest.skip(f"no real capture in {REAL_TRIPS}")
    source = parse_trip(trip_file.read_bytes())
    frames = [BusFrame(BOOT_MS + f.ms, f.can_id, f.data) for f in source.frames]
    run = run_trip(sim_trip, tmp_path / "real", frames)
    assert run.counters["rx_dropped"] == "0" and run.counters["archive_lost"] == "0"
    assert archived(run.trips) == kept(frames)


def sim_coverage() -> ModuleType:
    spec = importlib.util.spec_from_file_location("sim_coverage", ROOT / "firmware" / "tools" / "sim_coverage.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclasses look their module up
    spec.loader.exec_module(module)
    return module


def test_share_of_firmware_main_run(sim_trip, tmp_path):
    """Every file of main/ counted, those the simulation does not build at 0 %. Runs its own scenarios: the share
    does not depend on which other tests ran."""
    run_trip(sim_trip, tmp_path / "cov", fabricated_trip(), time_ms=UNIX_AT_BOOT)
    run_trip(sim_trip, tmp_path / "cov-flash", fabricated_trip()[:3000], sd=False)
    tool = sim_coverage()
    rows = tool.report(BUILD / "main", ROOT / "firmware" / "main")
    assert len(rows) == len(list((ROOT / "firmware" / "main").glob("*.c")))
    assert {r.name for r in rows if r.built} == {
        "archive.c",
        "auto_mode.c",
        "can_node.c",
        "poll_plan.c",
        "status_led.c",
    }
    assert tool.share(rows) >= MIN_MAIN_SHARE
