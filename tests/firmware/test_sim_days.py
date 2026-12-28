"""Days of the board drawn at random: one to three drives, and around them networks that come and go, a NAS that stops
answering, uploads cut, a card that fails, power lost, a head unit on the key, a driver at the Stop & Start button, an
engine computer that falls silent, a bus with errors. Whatever the day:

- each frame that the board received reaches the NAS once, in order, at its time, but for what a power cut or a dead
  card takes with it, which is one piece;
- it transmits only the requests of the white list and at most one press of the button for each ignition, never when the
  driver has touched it before;
- it ends asleep, with nothing left to send once the home network has been there long enough.

The days follow the firmware: each version goes through others. DCIPHER_DAYS: how many; DCIPHER_DAY: one alone, by its
number, as a failure names it.
"""

from __future__ import annotations

import os
import random
import zlib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest
from simrun import BOOT_MS, HOME, ROOT, BusFrame, NetRun, Wifi, archived, delivered, kept, local_nas, run_net
from test_sim_stopstart import (
    AUTO_RESTART,
    AUTO_STOP,
    BUTTON_EVERY_MS,
    OFF,
    PRESS_TX,
    RUNNING,
    SETTLE_S,
    START,
    START_S,
    car,
)

from dcipher.infrastructure.tripformat import parse_trip

DAYS = int(os.environ.get("DCIPHER_DAYS", "48"))
PARTS = 8  # for as many processes
HOLD_S = 900  # TS_SLEEP_DELAY_MS + TS_HOLD_MAX_MS: silence after which the board sleeps, whatever is left to send
CAPTURE_GAP_S = 10  # of silence, that closes a capture
LAMPS, DIAGNOSTIC = {0x41A, 0x41D}, {0x7E0, 0x7E8}
READ_ONLY = {0x01, 0x03, 0x09, 0x22, 0x19}  # services of the white list; 0x3x: flow control of a long answer


def first_day() -> int:
    if day := os.environ.get("DCIPHER_DAY"):
        return int(day)
    sources = sorted((ROOT / "firmware" / "main").glob("*.[ch]"))
    return zlib.crc32(b"".join(path.read_bytes() for path in sources)) % 1_000_000


@dataclass
class Day:
    """What happens, all of it drawn from its number."""

    number: int
    frames: list[BusFrame] = field(default_factory=list)
    ignitions: list[tuple[int, int, int | None]] = field(default_factory=list)  # from, to, driver's first touch (ms)
    options: list[str] = field(default_factory=list)
    cut: tuple[int, int] | None = None
    around: list[Wifi] = field(default_factory=list)
    nas_down: list[tuple[float, float]] = field(default_factory=list)
    power_cut: str = ""
    card_fails: bool = False
    hears: bool = True

    def __post_init__(self) -> None:
        self.chance = random.Random(self.number)
        for _ in range(self.chance.randint(1, 3)):
            self.drive()
        self.end_s = self.frames[-1].t_ms / 1000
        self.network()
        self.faults()

    def happens(self, percent: float) -> bool:
        return self.chance.random() * 100 < percent

    def drive(self) -> None:
        """One more ignition, right after the last one or some time later: a stop of a minute, or a night's sleep."""
        steps = [*START, (RUNNING, self.chance.uniform(3, 45))]
        if self.happens(30):
            steps += [
                (AUTO_STOP, self.chance.uniform(1, 8)),
                (AUTO_RESTART, 0.5),
                (RUNNING, self.chance.uniform(5, 20)),
            ]
        steps.append((OFF, self.chance.uniform(0.5, 4)))
        length = sum(seconds for _, seconds in steps)
        touches = [self.chance.uniform(START_S, length - 1) for _ in range(self.chance.choice([0, 0, 0, 1, 2]))]
        after = self.chance.choice([0, 0, self.chance.uniform(1, 60), self.chance.uniform(400, 1500)])
        shift = self.frames[-1].t_ms + 10 + round(after * 1000) - BOOT_MS if self.frames else 0
        came = car(steps, touches, state_after_ms=self.chance.randrange(15, 98), state_every_ms=100)
        self.frames += [replace(one, t_ms=one.t_ms + shift) for one in came]
        self.ignitions.append(
            (BOOT_MS + shift, self.frames[-1].t_ms, BOOT_MS + shift + int(min(touches) * 1000) if touches else None)
        )

    def network(self) -> None:
        """Home in the end, long enough for all that is left; before, there or not, and other holes."""
        leaves, back = sorted(self.chance.uniform(0, self.end_s + 200) for _ in range(2))
        if self.happens(50):
            self.around = [Wifi(*HOME)]
        elif self.happens(50):
            self.around = [Wifi(*HOME, from_s=back)]
        else:
            self.around = [Wifi(*HOME, to_s=leaves), Wifi(*HOME, from_s=back)]
        if self.happens(40):
            start = self.chance.uniform(0, self.end_s + 60)
            self.nas_down = [(start, start + self.chance.uniform(5, 200))]
        if self.happens(30):
            self.cut = (self.chance.randint(1, 3), self.chance.randint(0, 40_000))
        if self.happens(30):
            self.options += ["--rate", str(self.chance.choice([20_000, 60_000, 200_000]))]
        if self.happens(10):
            self.options.append(self.chance.choice(["--old-nas", "--spoil-deflate"]))
        if self.happens(20):
            start = self.chance.uniform(0, self.end_s)
            self.options += ["--scan-fail", f"{start:.3f}:{start + self.chance.uniform(1, 60):.3f}"]

    def faults(self) -> None:
        self.hears = self.happens(85)
        if self.happens(80):
            mute = self.chance.uniform(0, self.end_s)
            until = mute + self.chance.choice([0, self.chance.uniform(0.2, 20)])
            self.options += ["--poll", "--ecu", f"{mute:.3f}:{until:.3f}:33"]
        if self.happens(10):
            start = self.chance.uniform(0, self.end_s)
            self.options += ["--tx-refuse", f"{start:.3f}:{start + self.chance.uniform(0.1, 10):.3f}"]
        if self.happens(30):  # the arbitration lost for a while, or errors: often as the board presses the button
            came, *_ = self.chance.choice(self.ignitions)
            near = came / 1000 + START_S + SETTLE_S
            start = self.chance.choice([self.chance.uniform(near - 1, near + 1), self.chance.uniform(0, self.end_s)])
            self.options += ["--tx-lose", f"{start:.3f}:{start + self.chance.choice([0.03, 0.2, 2, 20]):.3f}"]
            if self.happens(50):
                start += self.chance.choice([0, 0.01, 0.05, self.chance.uniform(0, 5)])
                self.options += ["--bus-errors", f"{start:.3f}:{start + self.chance.uniform(0.05, 30):.3f}"]
        elif self.happens(5):
            self.options += ["--bus-errors", f"{self.chance.uniform(0, self.end_s):.3f}:0"]
        if self.happens(25):
            self.power_cut = f"{self.chance.uniform(2, self.end_s + 100):.3f}:{self.chance.uniform(1, 40):.3f}"
        elif self.happens(15):
            self.card_fails = True
            self.options += ["--sd-fail", f"{self.chance.uniform(0, self.end_s):.3f}"]
        if self.happens(40):
            on = self.chance.uniform(0, self.end_s / 2)
            self.options += ["--head-unit", f"{on:.3f}:{self.chance.uniform(on + 1, self.end_s + 30):.3f}"]

    def run(self, sim: Path, work: Path) -> tuple[NetRun, list[tuple[int, str]]]:
        tx = work / "tx.txt"
        options = ["--tx-log", str(tx), "--stop-start", "hears" if self.hears else "deaf", *self.options]
        with local_nas(work / "nas") as nas:
            result = run_net(
                sim,
                work / "board",
                self.frames,
                nas,
                around=self.around,
                nas_down=self.nas_down,
                cut=self.cut,
                options=options,
                per_boot=lambda n: ["--power-cut", self.power_cut] if n == 0 and self.power_cut else [],
            )
        sent = [line.split(maxsplit=1) for line in (tx.read_text().splitlines() if tx.exists() else [])]
        return result, [(int(ms), frame) for ms, frame in sent]


def check_transmitted(day: Day, sent: list[tuple[int, str]]) -> None:
    presses = [ms for ms, frame in sent if frame == PRESS_TX]
    for _, frame in sent:
        if frame != PRESS_TX:
            can_id, data = frame.split()
            raw = bytes.fromhex(data)
            assert can_id == "7E0" and (raw[0] >> 4 == 3 or (raw[0] >> 4 == 0 and raw[1] in READ_ONLY)), frame
    for start, end, touched in day.ignitions:
        inside = [ms for ms in presses if start <= ms <= end]
        assert len(inside) <= 1, f"presses at {inside}"
        # The driver's touch is on the bus at the next frame of the button.
        assert touched is None or all(ms < touched + BUTTON_EVERY_MS for ms in inside), f"{inside}, driver at {touched}"
        presses = [ms for ms in presses if ms not in inside]
    assert not presses, f"pressed with the car off: {presses}"


def heard(frames: list[tuple[int, int, bytes]]) -> list[tuple[int, int, bytes]]:
    """Without what the car answers to the board itself: the replies of the engine computer, and the state of the Stop &
    Start, which follows the board's press."""
    return [(ms, can_id, b"" if can_id in LAMPS else data) for ms, can_id, data in frames if can_id not in DIAGNOSTIC]


def common_start(some: list[Any], other: list[Any]) -> int:
    return next((n for n, (a, b) in enumerate(zip(some, other, strict=False)) if a != b), min(len(some), len(other)))


def check_kept(day: Day, work: Path, result: NetRun) -> None:
    """The captures as the NAS got them, against what the board received."""
    last = result.counters
    assert last["end"] == "asleep" and last["rx_dropped"] == "0", last
    captures = [parse_trip(path.read_bytes()) for path in sorted((work / "nas/data/archive").glob("*/*.bin"))]
    got = heard(archived(captures, result.boots))
    expected = heard(kept(delivered(day.frames, result.boots)))
    if last["unsent"] != "0":  # the network was not there long enough after the last silence
        assert float(last["asleep_s"]) >= day.end_s + HOLD_S, last
        assert last["archive_lost"] == "0" and got == expected[: len(got)], last
    elif day.power_cut or day.card_fails:
        # One hole at most: from there on, all of it again.
        start = common_start(got, expected)
        assert got[start:] == expected[len(expected) - (len(got) - start) :]
        if day.power_cut and len(result.boots) > 1 and got != expected:
            assert len(got) - start >= len(heard(kept(delivered(day.frames, result.boots[1:]))))
    else:
        assert last["archive_lost"] == "0" and got == expected, last


@pytest.mark.parametrize("part", range(PARTS))
def test_whatever_the_day_nothing_is_lost_and_nothing_else_is_sent(sim_trip, tmp_path, part):
    alone = "DCIPHER_DAY" in os.environ
    for number in (
        [first_day()] if alone and not part else [] if alone else range(first_day() + part, first_day() + DAYS, PARTS)
    ):
        day = Day(number)
        result, sent = day.run(sim_trip, tmp_path / str(number))
        try:
            check_transmitted(day, sent)
            check_kept(day, tmp_path / str(number), result)
        except AssertionError as wrong:
            what = {k: v for k, v in vars(day).items() if k not in ("frames", "chance")}
            raise AssertionError(f"day {number}: {str(wrong)[:1500]}\n{what}") from None
