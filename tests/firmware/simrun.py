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
import uuid
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from simbuild import SIM_BUILD
from tripdata import BOARD_TOKEN, TripStore, ingest_server

from dcipher.domain.dating import Arrival
from dcipher.domain.recording import RecordingHeader, TripEvent, TripFrame
from dcipher.infrastructure.archive import ArchiveStore
from dcipher.infrastructure.definitions import read_definitions
from dcipher.infrastructure.tripformat import TripReader
from dcipher.web import reception
from dcipher.web.http import server as http_server

ROOT = Path(__file__).resolve().parents[2]
BUILD = SIM_BUILD
STEPS = BUILD / "steps"
REAL_TRIPS = Path(
    os.environ.get("DCIPHER_SIM_TRIPS", Path.home() / ".cache" / "voiture-ecu" / "wican-key-reference" / "trips")
)
RECORD = struct.Struct("<IIBB8s")
EXT, RTR = 1, 2
BOOT_MS = 1000  # first frame after the board's boot
UNIX_AT_BOOT = 1_765_000_000_000
TIMEOUT_S = 600
NAS_AT_BOOT = 1_800_000_000.0  # the local NAS's clock when the board first boots: it then follows world time
HOME = ("home", "home-password")
EXIT_RESTART, EXIT_POWER_CUT = 70, 71  # SIM_EXIT_RESTART, SIM_EXIT_POWER_CUT of sim_hw.h
MAX_BOOTS = 8


@dataclass(frozen=True)
class BusFrame:
    """One frame on the bus, at `t_ms` of world time (the board's uptime until it first restarts)."""

    t_ms: int
    can_id: int
    data: bytes
    flags: int = 0


@dataclass
class Capture:
    """What a recording of the board holds."""

    header: RecordingHeader
    frames: list[TripFrame]
    events: list[TripEvent]
    truncated: bool

    @classmethod
    def read(cls, path: Path) -> Capture:
        reader = TripReader(path)
        records = list(reader)
        return cls(
            reader.header,
            [record for record in records if isinstance(record, TripFrame)],
            [record for record in records if isinstance(record, TripEvent)],
            reader.truncated,
        )


@dataclass
class Run:
    """One run of sim_trip: its counters and the captures the NAS rebuilt from the archive."""

    counters: dict[str, str]  # of the last boot
    status: str  # the archive's part of the board status, as the NAS receives it
    trips: list[Capture]
    chunks: list[bytes]


def write_replay(path: Path, frames: list[BusFrame]) -> None:
    path.write_bytes(
        b"".join(RECORD.pack(f.t_ms, f.can_id, f.flags, len(f.data), f.data.ljust(8, b"\0")) for f in frames)
    )


BootOptions = Callable[[int], Sequence[str]]


def simulate(
    sim: Path,
    work: Path,
    frames: list[BusFrame],
    options: Sequence[str],
    *,
    sd: bool = True,
    per_boot: BootOptions | None = None,
    max_boots: int = MAX_BOOTS,
) -> list[str]:
    """One run in `work`: the bus replayed, the flash, the card and the board's state as files there. The program is
    started again after each restart or power cut, as the board boots again, until it sleeps with nothing left to wake
    it, `max_boots` times at most. `per_boot(n)`: options added to boot n (from 0). The output lines of every boot, in
    order."""
    work.mkdir(parents=True, exist_ok=True)
    write_replay(work / "replay.bin", frames)
    command = [str(sim), "--replay", str(work / "replay.bin"), "--flash", str(work / "flash.img")]
    command += ["--state", str(work / "state"), *options]
    if sd:
        command += ["--sd", str(work / "sd.img"), "--sd-mb", "64"]
    lines: list[str] = []
    for boot in range(max_boots):
        extra = list(per_boot(boot)) if per_boot is not None else []
        done = subprocess.run(command + extra, capture_output=True, text=True, timeout=TIMEOUT_S, check=False)
        lines += done.stdout.splitlines()
        if done.returncode == 0:
            return lines
        assert done.returncode in (EXIT_RESTART, EXIT_POWER_CUT), done.stderr
    raise AssertionError(f"still booting after {max_boots} boots")


def counters_of(line: str) -> dict[str, str]:
    return dict(word.split("=", 1) for word in shlex.split(line))


def boots_of(lines: list[str]) -> list[dict[str, str]]:
    """The counters of each boot."""
    return [counters_of(line) for line in lines if line.startswith("end=")]


def delivered(frames: list[BusFrame], boots: list[dict[str, str]]) -> list[BusFrame]:
    """The frames the controller received, over every boot (sim_bus_delivered)."""
    out = []
    for boot in boots:
        for run in filter(None, boot["runs"].split(",")):
            first, last = map(int, run.split("-"))
            out += frames[first : last + 1]
    return out


def run_trip(sim: Path, work: Path, frames: list[BusFrame], *, sd: bool = True, time_ms: int = 0) -> Run:
    """A run without network: the archive read back chunk by chunk into files, handed to the NAS's archive store."""
    out = work / "out"
    options = ["--out", str(out)] + (["--time-ms", str(time_ms)] if time_ms else [])
    out.mkdir(parents=True)
    lines = simulate(sim, work, frames, options, sd=sd)
    assert len(boots_of(lines)) == 1
    trips, chunks = stored_captures(out, work / "nas")
    return Run(counters_of(lines[0]), lines[1], trips, chunks)


def stored_captures(out: Path, nas: Path) -> tuple[list[Capture], list[bytes]]:
    """The chunks a run without network read back (`out`) handed to the NAS's archive store in `nas`: its captures,
    each as the board recorded it, and the chunks."""
    store = ArchiveStore(nas)
    chunks = []
    for chunk in sorted(out.glob("*.bin")):
        card, first = chunk.stem.split("-")
        chunks.append(chunk.read_bytes())
        result = store.receive(card, int(first), chunks[-1], Arrival(0, 0, NAS_AT_BOOT))
        assert result.gaps == 0 and result.duplicate == 0
    trips = [Capture.read(path) for path in sorted(nas.glob("*/*.bin"))]
    keep_steps({step for trip in trips for step in firmware_tool("likeness").told_by_events(trip.events)})
    return trips, chunks


def kept(frames: list[BusFrame]) -> list[tuple[int, int, bytes]]:
    """What the board must archive: standard data frames, as they came."""
    return [(f.t_ms, f.can_id, f.data) for f in frames if not f.flags]


def archived(trips: list[Capture], boots: list[dict[str, str]] | None = None) -> list[tuple[int, int, bytes]]:
    """The frames of the trips, at their world time: a trip's times count from the boot that recorded it (its boot_id,
    found in `boots`; without them, a single boot at world time 0)."""
    at = {int(b["boot_id"]): int(b["world_ms"]) for b in boots or []}
    ordered = sorted(trips, key=lambda t: at.get(t.header.boot_id, 0) + t.header.start_uptime_ms)
    return [
        (at.get(t.header.boot_id, 0) + t.header.start_uptime_ms + f.ms, f.can_id, f.data)
        for t in ordered
        for f in t.frames
    ]


def fabricated_trip(lengths_ms: tuple[int, int] = (40_000, 25_000)) -> list[BusFrame]:
    """Two captures 15 s apart (more than the 10 s of silence that closes one), each of several sectors: engine speed,
    frames of 0 to 8 bytes, bursts in the same millisecond, an extended and a remote frame the board must leave out.
    The default lengths fit in one upload; long_trip() takes several."""
    rng = random.Random(7)
    frames: list[BusFrame] = []
    first, second = lengths_ms
    for start, length_ms in ((BOOT_MS, first), (BOOT_MS + first + 15_000, second)):
        for t in range(start, start + length_ms, 7):
            frames.append(BusFrame(t, 0x186, (1600 * 8).to_bytes(2, "big") + bytes(6)))
            for _ in range(rng.randrange(0, 4)):  # same millisecond
                size = rng.randrange(0, 9)
                frames.append(BusFrame(t, rng.randrange(0x100, 0x7FF), rng.randbytes(size)))
        frames.append(BusFrame(start + 500, 0x18DAF110, bytes(8), EXT))
        frames.append(BusFrame(start + 600, 0x7E8, b"", RTR))
    return sorted(frames, key=lambda f: f.t_ms)  # stable: a burst keeps its order


def long_trip() -> list[BusFrame]:
    """The fabricated trip over about 300 sectors: three uploads (ARCHIVE_CHUNK_SECTORS of archive.h)."""
    return fabricated_trip((300_000, 100_000))


def real_trips() -> list[Path]:
    return sorted(REAL_TRIPS.glob("*.bin")) if REAL_TRIPS.is_dir() else []


def firmware_tool(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / "firmware" / "tools" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # its dataclasses look their module up
    spec.loader.exec_module(module)
    return module


# ------------------------------------------------------------------------------------------------ with network ----


class BoardClock:
    """`time` for the NAS code: the wall clock follows the simulated world's (NAS_AT_BOOT + world time, which the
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
    clock: BoardClock

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"


@contextlib.contextmanager
def local_nas(
    root: Path, board_env: str | None = None, definitions: Path = ROOT / "definitions.yaml"
) -> Iterator[LocalNas]:
    """`board_env`: the settings it serves to the board, as in the file of `--board-config`; `definitions`: where its
    list of requests comes from."""
    root.mkdir(parents=True)
    settings = None
    if board_env is not None:
        settings = root / "board.env"
        settings.write_text(board_env)
    clock = BoardClock(root / "clock")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(reception, "time", clock)
        mp.setattr(http_server, "time", clock)
        store = TripStore(root / "data", read_definitions(definitions))
        with ingest_server(store, settings) as server:
            yield LocalNas(store, server, clock)
    keep_steps(firmware_tool("likeness").steps(root / "data"))


def keep_steps(steps: set[str]) -> None:
    """Leaves what the board went through where `likeness.py hold` looks for it."""
    STEPS.mkdir(parents=True, exist_ok=True)
    (STEPS / f"{uuid.uuid4().hex}.json").write_text(json.dumps(sorted(steps)))


@dataclass
class NetRun:
    """One run of sim_trip with its network: its counters, and what the NAS holds afterwards."""

    counters: dict[str, str]  # of the last boot
    boots: list[dict[str, str]]
    archive: dict[str, Any]  # the archive's part of the board status at the end of the run
    trips: list[Capture]  # those the NAS made
    trip_files: list[bytes]
    device: dict[str, Any] | None  # last board status received


@dataclass(frozen=True)
class Wifi:
    """A network around the board, visible from `from_s` to `to_s` of world time (None: until the end)."""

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
    options: Sequence[str] = (),
    per_boot: BootOptions | None = None,
    max_boots: int = MAX_BOOTS,
) -> NetRun:
    """A run whose board is provisioned with the `known` networks and uploads to `nas` through the networks `around`
    it. `nas_down`: windows (s of world time) where the NAS refuses connections; `cut`: (nth archive upload, body bytes
    before the link drops); `rate`: link throughput in bytes/s; `options`, `per_boot`: more options of sim_trip, for
    every boot or for boot n (simulate)."""
    options = ["--nas", nas.url, "--token", BOARD_TOKEN, "--clock", str(nas.clock.path), *options]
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
    lines = simulate(sim, work, frames, options, per_boot=per_boot, max_boots=max_boots)
    nas.store.make_trips()
    files = nas.store.recordings()
    device_file = nas.store.status / "device.json"
    device = json.loads(device_file.read_text(encoding="utf-8")) if device_file.exists() else None
    archive = json.loads("{" + lines[-1].removeprefix("status=") + "}")["archive"]
    boots = boots_of(lines)
    trips = [Capture.read(path) for path in files]
    return NetRun(boots[-1], boots, archive, trips, [path.read_bytes() for path in files], device)
