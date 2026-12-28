"""Stop & Start off by default (stopstart.c, auto_mode.c, board_can.c), with a car whose engine computer follows the
presses of the button that it reads: one press per ignition cycle, when the engine computer can see it, never against
the driver, and what became of it in the trip the NAS receives.

Times are seconds of world time.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest
from simrun import BOOT_MS, BusFrame, NetRun, local_nas, run_net

BUTTON_ID = 0x4AC
BUTTON_EVERY_MS, BUTTON_AT_MS = 100, 10
RELEASED, PRESSED = bytes.fromhex("838c4820a0"), bytes.fromhex("838c4810a0")
PRESS_TX = f"{BUTTON_ID:03X} {PRESSED.hex().upper()}"
SETTLE_S = 12  # SS_SETTLE_MS
PRESSED_NOTE, OFF_NOTE, NO_EFFECT_NOTE, UNSENT_NOTE = "01", "02", "03", "04"  # ss_note_t
OFF, ACCESSORY, IGNITION, STARTING, RUNNING, AUTO_RESTART, AUTO_STOP = 3, 4, 5, 6, 7, 8, 9
START = [(ACCESSORY, 1.0), (IGNITION, 1.0), (STARTING, 0.5)]
START_S = sum(seconds for _, seconds in START)
SINGLE = [*START, (RUNNING, 40.0), (OFF, 3.0)]


def car(
    steps: Sequence[tuple[int, float]],
    presses_s: Sequence[float] = (),
    state_after_ms: int = 55,
    state_every_ms: int = 100,
) -> list[BusFrame]:
    """The bus over `steps` (vehicle state, how long): engine speed every 10 ms, the vehicle state and the button every
    100 ms. `presses_s`: the driver's presses, 0.2 s each, from the first frame. The engine computer has its own clock:
    its two frames start `state_after_ms` after a frame of the button, then come every `state_every_ms`."""
    frames, t = [], BOOT_MS
    for state, seconds in steps:
        rpm = 1600 * 8 if state == RUNNING else 0
        end = t + round(seconds * 1000)
        for ms in range(t, end, 10):
            frames.append(BusFrame(ms, 0x186, rpm.to_bytes(2, "big") + bytes(5)))
            phase = (ms - BOOT_MS) % BUTTON_EVERY_MS
            if phase == 0:
                frames.append(BusFrame(ms, 0x350, bytes([0xC0 | state, 0x53]) + bytes(6)))
            elif phase == BUTTON_AT_MS:
                held = any(at <= (ms - BOOT_MS) / 1000 < at + 0.2 for at in presses_s)
                frames.append(BusFrame(ms, BUTTON_ID, PRESSED if held else RELEASED))
        t = end
    for ms in range(BOOT_MS + BUTTON_AT_MS + state_after_ms, t, state_every_ms):
        frames += [BusFrame(ms, 0x41A, bytes(4)), BusFrame(ms, 0x41D, bytes([0x50, 0, 0]))]
    return sorted(frames, key=lambda f: f.t_ms)


def drive(
    sim: Path,
    work: Path,
    frames: list[BusFrame],
    *options: str,
    hears: bool = True,
    board_env: str | None = None,
) -> tuple[NetRun, list[int]]:
    """The run, and the times (ms) of the board's presses."""
    tx = work / "tx.txt"
    options = ("--tx-log", str(tx), "--stop-start", "hears" if hears else "deaf", *options)
    with local_nas(work / "nas", board_env) as nas:
        result = run_net(sim, work / "board", frames, nas, options=options)
    sent = [line.split(maxsplit=1) for line in (tx.read_text().splitlines() if tx.exists() else [])]
    others = {line for _, line in sent if not line.startswith("7E0 ")}
    assert others <= {PRESS_TX}  # nothing else than the polling and this exact frame
    return result, [int(ms) for ms, line in sent if line == PRESS_TX]


def notes(result: NetRun) -> list[str]:
    return [e.detail for trip in result.trips for e in trip.events if e.kind == "stop_start"]


def lamp(result: NetRun) -> list[bool]:
    """The lamp of the button (function off) at the end of each trip's engine run, as the car broadcast it."""
    out = []
    for trip in result.trips:
        running = [f.ms for f in trip.frames if f.can_id == 0x186 and f.data[0]]
        last = [f for f in trip.frames if f.can_id == 0x41A and f.ms <= running[-1]][-1]
        out.append(bool(last.data[0] & 0x04))
    return out


# Where the engine computer's cycle falls after a frame of the button: anywhere, from one start to the next.
@pytest.mark.parametrize("state_after_ms", [15, 40, 65, 85, 97])
def test_pressed_once_where_the_engine_computer_reads_it(sim_trip, tmp_path, state_after_ms):
    frames = car(SINGLE, state_after_ms=state_after_ms)
    result, presses = drive(sim_trip, tmp_path, frames, "--poll", "--ecu", "0:0:33")
    (at,) = presses
    assert BOOT_MS + (START_S + SETTLE_S) * 1000 <= at < BOOT_MS + (START_S + SETTLE_S) * 1000 + 200
    assert all(f.t_ms != at for f in frames if f.can_id == BUTTON_ID)  # never together on the bus
    assert notes(result) == [PRESSED_NOTE, OFF_NOTE] and lamp(result) == [True]
    assert result.device["poll"]["answers"] > 0 and result.device["poll"]["unsent"] == 0  # the polling goes on


def test_waits_for_a_moment_that_the_engine_computer_can_see(sim_trip, tmp_path):
    """Its cycle right after the button's frame leaves no room; the two clocks drift apart, and the press goes out."""
    cycles = round((START_S + SETTLE_S) * 1000 / 101)
    frames = car(SINGLE, state_after_ms=(5 - cycles) % 100, state_every_ms=101)
    result, presses = drive(sim_trip, tmp_path, frames, "--poll", "--ecu", "0:0:33")
    (at,) = presses
    assert at >= BOOT_MS + (START_S + SETTLE_S) * 1000 + 300
    assert notes(result) == [PRESSED_NOTE, OFF_NOTE] and lamp(result) == [True]


def test_each_ignition_has_its_press(sim_trip, tmp_path):
    """The bus never goes silent between the two: one capture for the board."""
    result, presses = drive(sim_trip, tmp_path, car([*SINGLE, *SINGLE]), "--poll", "--ecu", "0:0:33")
    assert len(presses) == 2 and presses[1] - presses[0] > 40_000
    assert notes(result) == [PRESSED_NOTE, OFF_NOTE] * 2


@pytest.mark.parametrize(
    ("steps", "driver_s"),
    [
        (SINGLE, [START_S + 3]),  # turns it off before the board
        (SINGLE, [START_S + 3, START_S + 6]),  # and back on: wanted on
        ([*START, (RUNNING, 20.0), (AUTO_STOP, 5.0), (AUTO_RESTART, 0.5), (RUNNING, 30.0), (OFF, 3.0)], [5.0, 8.0]),
    ],
    ids=["off", "off then on", "on, with an automatic stop"],
)
def test_the_driver_decides(sim_trip, tmp_path, steps, driver_s):
    result, presses = drive(sim_trip, tmp_path, car(steps, driver_s), "--poll", "--ecu", "0:0:33")
    assert presses == [] and notes(result) == []
    assert lamp(result) == [len(driver_s) == 1]


def test_turned_back_on_by_the_driver_it_stays_on(sim_trip, tmp_path):
    result, presses = drive(sim_trip, tmp_path, car(SINGLE, [START_S + 20]), "--poll", "--ecu", "0:0:33")
    assert len(presses) == 1 and notes(result) == [PRESSED_NOTE, OFF_NOTE]
    assert lamp(result) == [False]


def test_without_effect_it_does_not_insist(sim_trip, tmp_path):
    result, presses = drive(sim_trip, tmp_path, car(SINGLE), "--poll", "--ecu", "0:0:33", hears=False)
    assert len(presses) == 1 and notes(result) == [PRESSED_NOTE, NO_EFFECT_NOTE]
    assert lamp(result) == [False]


def test_refused_by_the_can_driver_it_does_not_insist(sim_trip, tmp_path):
    window = f"{START_S + SETTLE_S:g}:{START_S + SETTLE_S + 5:g}"
    result, presses = drive(sim_trip, tmp_path, car(SINGLE), "--poll", "--ecu", "0:0:33", "--tx-refuse", window)
    assert presses == [] and notes(result) == [UNSENT_NOTE]


@pytest.mark.parametrize("errors_s", [0, 9])
def test_a_press_that_the_bus_loses_goes_again_at_once_or_never(sim_trip, tmp_path, errors_s):
    """Lost to a frame of the car, it goes again a few milliseconds later; but not once the bus is well again, seconds
    later, when the driver may have touched the button."""
    sound = tmp_path / "sound"
    sound.mkdir()
    polls = ("--poll", "--ecu", "0:0:33")
    _, (at,) = drive(sim_trip, sound, car(SINGLE), *polls)
    lost = ("--tx-lose", f"{(at - 1) / 1000}:{(at + 12) / 1000}")
    errors = ("--bus-errors", f"{(at + 2) / 1000}:{at / 1000 + errors_s}") if errors_s else ()
    result, presses = drive(sim_trip, tmp_path, car(SINGLE), *polls, *lost, *errors)
    assert int(result.counters["tx_lost"]) > 0
    if errors_s:
        assert presses == [] and notes(result) == [PRESSED_NOTE, NO_EFFECT_NOTE]
    else:
        assert len(presses) == 1 and at + 12 <= presses[0] < at + 25 and notes(result) == [PRESSED_NOTE, OFF_NOTE]


def test_a_board_woken_up_on_the_road_does_not_press(sim_trip, tmp_path):
    result, presses = drive(sim_trip, tmp_path, car([(RUNNING, 40.0), (OFF, 3.0)]), "--poll", "--ecu", "0:0:33")
    assert presses == [] and notes(result) == []


def test_turned_off_from_the_nas(sim_trip, tmp_path):
    """The setting reaches the board during the first drive, and holds from the next boot on; the polling stays."""
    first = car(SINGLE)
    later = [replace(f, t_ms=f.t_ms + first[-1].t_ms + 60_000) for f in car(SINGLE)]
    result, presses = drive(
        sim_trip, tmp_path, first + later, "--poll", "--ecu", "0:0:33", board_env="POLL=1\nSTOPSTART=0\n"
    )
    assert len(result.boots) == 2 and len(presses) == 1 and presses[0] < first[-1].t_ms
    assert notes(result) == [PRESSED_NOTE, OFF_NOTE] and lamp(result) == [True, False]
    assert all(any(f.can_id == 0x7E8 for f in trip.frames) for trip in result.trips)


def test_a_board_that_does_not_poll_does_not_press(sim_trip, tmp_path):
    """Listen-only: the controller has no TX pin, and the simulated one aborts on any transmission."""
    result, presses = drive(sim_trip, tmp_path, car(SINGLE))
    assert presses == [] and notes(result) == [] and lamp(result) == [False]
