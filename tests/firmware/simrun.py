"""Runs of the simulated firmware (firmware/test/sim/sim_trip.c) and what the NAS code makes of them, shared by the
trip and network tests."""

from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import random
import shlex
import struct
import subprocess
import sys
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from tripdata import BOARD_TOKEN, bins, bus_store, ingest_server

from dcipher.core import web
from dcipher.core.archive import ArchiveStore
from dcipher.core.captures import SETTLE_SECONDS
from dcipher.core.tripfile import Trip, parse_trip
from dcipher.core.tripstore import TripStore
from dcipher.server import ingest

ROOT = Path(__file__).resolve().parents[2]
BUILD = Path.home() / ".cache" / "voiture-ecu" / "firmware-sim"
REAL_TRIPS = Path(os.environ.get("DCIPHER_SIM_TRIPS", BUILD.parent / "wican-key-reference" / "trips"))
RECORD = struct.Struct("<IIBB8s")
EXT, RTR = 1, 2
BOOT_MS = 1000  # first frame after the board's boot
UNIX_AT_BOOT = 1_765_000_000_000
TIMEOUT_S = 600
NAS_AT_BOOT = 1_800_000_000.0  # the local NAS's clock when the board boots: it then follows the board's uptime
HOME = ("home", "home-password")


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


def write_replay(path: Path, frames: list[BusFrame]) -> None:
    path.write_bytes(
        b"".join(RECORD.pack(f.t_ms, f.can_id, f.flags, len(f.data), f.data.ljust(8, b"\0")) for f in frames)
    )


def simulate(sim: Path, work: Path, frames: list[BusFrame], options: Sequence[str], *, sd: bool = True) -> list[str]:
    """One run in `work`: the bus replayed, the flash and the card as files there. Its output lines."""
    work.mkdir(parents=True, exist_ok=True)
    write_replay(work / "replay.bin", frames)
    command = [str(sim), "--replay", str(work / "replay.bin"), "--flash", str(work / "flash.img"), *options]
    if sd:
        command += ["--sd", str(work / "sd.img"), "--sd-mb", "64"]
    done = subprocess.run(command, capture_output=True, text=True, timeout=TIMEOUT_S, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout.splitlines()


def counters_of(line: str) -> dict[str, str]:
    return dict(word.split("=", 1) for word in shlex.split(line))


def run_trip(sim: Path, work: Path, frames: list[BusFrame], *, sd: bool = True, time_ms: int = 0) -> Run:
    """A run without network: the archive read back chunk by chunk into files, handed to the NAS's archive store."""
    out = work / "out"
    options = ["--out", str(out)] + (["--time-ms", str(time_ms)] if time_ms else [])
    out.mkdir(parents=True)
    lines = simulate(sim, work, frames, options, sd=sd)
    store = ArchiveStore(work / "nas")
    chunks = []
    for chunk in sorted(out.glob("*.bin")):
        card, first = chunk.stem.split("-")
        chunks.append(chunk.read_bytes())
        result = store.receive(card, int(first), chunks[-1])
        assert result.gaps == 0 and result.duplicate == 0
    trips = [parse_trip(p.read_bytes()) for p in sorted((work / "nas").glob("*/*.bin"))]
    return Run(counters_of(lines[0]), lines[1], trips, chunks)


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


def real_trips() -> list[Path]:
    return sorted(REAL_TRIPS.glob("*.bin")) if REAL_TRIPS.is_dir() else []


def sim_coverage() -> ModuleType:
    spec = importlib.util.spec_from_file_location("sim_coverage", ROOT / "firmware" / "tools" / "sim_coverage.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclasses look their module up
    spec.loader.exec_module(module)
    return module


# ------------------------------------------------------------------------------------------------ with network ----


class BoardClock:
    """`time` for the NAS code: the wall clock follows the simulated board's (NAS_AT_BOOT + its uptime, which the
    simulation writes to `path` before each request), so that a run gives the same bytes every time and the NAS sees
    time pass as the board does. The monotonic clock stays real (server housekeeping)."""

    monotonic = staticmethod(time.monotonic)

    def __init__(self, path: Path) -> None:
        self.path = path

    def time(self) -> float:
        raw = self.path.read_bytes() if self.path.exists() else b""
        return NAS_AT_BOOT + (int.from_bytes(raw, "little") / 1000 if len(raw) == 8 else 0)


@dataclass
class LocalNas:
    """The reception service of the NAS, unchanged, on a free port of the laptop."""

    store: TripStore
    server: Any
    log: list[str]
    clock: BoardClock

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"


@contextlib.contextmanager
def local_nas(root: Path) -> Iterator[LocalNas]:
    log: list[str] = []
    root.mkdir(parents=True)
    clock = BoardClock(root / "clock")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(ingest, "time", clock)
        mp.setattr(web, "time", clock)
        store = bus_store(root)
        with ingest_server(store, log=log.append) as server:
            yield LocalNas(store, server, log, clock)


@dataclass
class NetRun:
    """One run of sim_trip with its network: its counters, and what the NAS holds afterwards."""

    counters: dict[str, str]
    archive: dict[str, Any]  # the archive's part of the board status at the end of the run
    trips: list[Trip]  # published by the NAS once the captures went silent
    trip_files: list[bytes]
    device: dict[str, Any] | None  # last board status received


@dataclass(frozen=True)
class Wifi:
    """A network around the board, visible from `from_s` to `to_s` of uptime (None: until the end)."""

    ssid: str
    password: str
    from_s: float = 0
    to_s: float | None = None
    rssi: int = -60

    def option(self) -> str:
        to = "-" if self.to_s is None else f"{self.to_s:g}"
        return f"{self.ssid}:{self.password}:{self.rssi}:{self.from_s:g}:{to}"


def run_net(
    sim: Path,
    work: Path,
    frames: list[BusFrame],
    nas: LocalNas,
    *,
    around: Sequence[Wifi] = (Wifi(*HOME),),
    known: Sequence[tuple[str, str]] = (HOME,),
    nas_down: Sequence[tuple[float, float]] = (),
    cut: tuple[int, int] | None = None,
    rate: int | None = None,
) -> NetRun:
    """A run whose board is provisioned with the `known` networks and uploads to `nas` through the networks `around`
    it. `nas_down`: windows (s of uptime) where the NAS refuses connections; `cut`: (nth archive upload, body bytes
    before the link drops); `rate`: link throughput in bytes/s."""
    options = ["--nas", nas.url, "--token", BOARD_TOKEN, "--clock", str(nas.clock.path)]
    for ssid, password in known:
        options += ["--net", f"{ssid}:{password}"]
    for wifi in around:
        options += ["--wifi", wifi.option()]
    for start, end in nas_down:
        options += ["--nas-down", f"{start:g}:{end:g}"]
    if cut is not None:
        options += ["--cut", f"{cut[0]}:{cut[1]}"]
    if rate is not None:
        options += ["--rate", str(rate)]
    lines = simulate(sim, work, frames, options)
    nas.server.cutting.settle(nas.clock.time() + SETTLE_SECONDS + 1)  # the captures went silent: published
    nas.server.cutting.join()
    files = [p.read_bytes() for p in bins(nas.store)]
    device_file = nas.store.status / "device.json"
    device = json.loads(device_file.read_text(encoding="utf-8")) if device_file.exists() else None
    archive = json.loads("{" + lines[1].removeprefix("status=") + "}")["archive"]
    return NetRun(counters_of(lines[0]), archive, [parse_trip(f) for f in files], files, device)
