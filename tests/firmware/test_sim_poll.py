"""Polling with an engine computer on the simulated bus (tripcore.c, auto_mode.c), with the project's list: a request
that had answered is never removed for the rest of the trip. The engine computer goes silent for 30 s: the requests
asked often are paused, asked every 10 s, and each goes back to its period at its first answer. A PID the engine
computer does not support is still removed. A request the CAN driver refuses is not a silence. A silence of a few
seconds, on the road or from the start of the trip, pauses and removes nothing. A list changed on the NAS is
followed from the next start on, and kept. The bus has its own faults: requests that lose the arbitration, a controller
that has seen errors.

Times are seconds of world time.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace

import pytest
from simrun import BOOT_MS, HOME, ROOT, BusFrame, NetRun, Wifi, local_nas, run_net

from dcipher.domain.boardtables.poll_plan import PollPlan
from dcipher.domain.recording import TripEvent
from dcipher.infrastructure.definitions import read_definitions

TRIP_S = 120
MUTE_S = (55, 85)
REFUSED_S = (108, 110)
TIMEOUT_S = read_definitions(ROOT / "definitions.yaml").timeout
UNSUPPORTED = "010033"  # service, identifier: PID 0x33, asked every 10 s
EVERY_PID = "00"  # --ecu: the PID left out is one the list does not ask
ANSWER_ID = 0x7E8
PAUSE_S = 10  # TC_POLL_PAUSE_MS
UNSENT_HOLD_S = 0.5  # TC_POLL_UNSENT_HOLD_MS
FAST = "222401"  # asked every 56 ms
FAST_PER_S = 17  # at least: the other requests share the 50 ms between two requests


def running_engine(trip_s: int = TRIP_S) -> list[BusFrame]:
    """One capture: the engine speed frame every 10 ms, at 1 600 rpm, then 3 s with the engine stopped, as the car's
    bus goes on after the ignition is turned off: the board only polls a running engine."""
    end = BOOT_MS + trip_s * 1000
    rpm = (1600 * 8).to_bytes(2, "big") + bytes(6)
    frames = [BusFrame(t, 0x186, rpm) for t in range(BOOT_MS, end, 10)]
    return frames + [BusFrame(t, 0x186, bytes(8)) for t in range(end, end + 3000, 10)]


def asked(tx_lines: list[str], request: str, from_s: float, to_s: float) -> int:
    """Requests `request` (service, identifier in hex) the board transmitted over a window."""
    sent = (request[:2] + request[4:] if request.startswith("01") else request).upper()  # a PID is one byte
    count = 0
    for line in tx_lines:
        ms, can_id, data = line.split()
        if can_id == "7E0" and data[2:].startswith(sent) and from_s * 1000 <= int(ms) < to_s * 1000:
            count += 1
    return count


def of_kind(events: list[TripEvent], kind: str) -> list[TripEvent]:
    return [e for e in events if e.kind == kind]


def test_a_request_that_answered_is_paused_then_resumes_and_an_unsupported_one_is_removed(sim_trip, tmp_path):
    tx = tmp_path / "tx.txt"
    options = ["--poll", "--tx-log", str(tx), "--ecu", f"{MUTE_S[0]}:{MUTE_S[1]}:{UNSUPPORTED[-2:]}"]
    options += ["--tx-refuse", f"{REFUSED_S[0]}:{REFUSED_S[1]}"]
    with local_nas(tmp_path / "nas") as nas:
        result = run_net(sim_trip, tmp_path / "board", running_engine(), nas, options=options)
    (boot,) = result.boots
    (trip,) = result.trips
    start_s = trip.header.start_uptime_ms / 1000
    lines = tx.read_text().splitlines()

    # never answered: removed at its fifth silence, and it alone
    assert [e.detail for e in of_kind(trip.events, "signal_dropped")] == [UNSUPPORTED]
    assert asked(lines, UNSUPPORTED, 0, MUTE_S[0]) == 5 and asked(lines, UNSUPPORTED, MUTE_S[0], TRIP_S) == 0

    # the silence: the requests asked several times per second are paused, none is removed. Every request waits 2 s for
    # its answer, one at a time: the fifth silence of each comes about 20 s into the silence.
    paused = {e.detail: start_s + e.ms / 1000 for e in of_kind(trip.events, "poll_paused")}
    assert set(paused) == {"222401", "222402"}
    assert all(MUTE_S[0] + 8 * TIMEOUT_S < at < MUTE_S[0] + 12 * TIMEOUT_S for at in paused.values())
    assert asked(lines, FAST, paused[FAST], MUTE_S[1]) == 0  # no longer several times per second

    # the engine computer answers again: each paused request resumes at its next try, 10 s after its pause
    resumed = {e.detail[:6]: e for e in of_kind(trip.events, "poll_resumed")}
    assert set(resumed) == set(paused)
    for request, event in resumed.items():
        at = start_s + event.ms / 1000
        assert MUTE_S[1] <= at < paused[request] + PAUSE_S + TIMEOUT_S + 0.1
        silent = int.from_bytes(bytes.fromhex(event.detail[6:]), "little")
        assert silent == 5 and asked(lines, request, paused[request], at) == 1  # the one that got its answer
    back = max(start_s + e.ms / 1000 for e in resumed.values())
    before = asked(lines, FAST, 47, 52)  # once the unsupported PID no longer holds the line
    assert before >= 5 * FAST_PER_S and abs(asked(lines, FAST, back + 1, back + 6) - before) <= 2  # its period again

    # the CAN driver refuses the requests for 2 s: noted once, no silence counted, then the number refused
    (unsent,) = of_kind(trip.events, "poll_unsent")
    (again,) = of_kind(trip.events, "poll_sent_again")
    refused = int.from_bytes(bytes.fromhex(again.detail[6:]), "little")
    assert REFUSED_S[0] <= start_s + unsent.ms / 1000 < REFUSED_S[0] + 1
    assert REFUSED_S[1] <= start_s + again.ms / 1000 < REFUSED_S[1] + 1
    assert refused == int(boot["tx_refused"]) == (REFUSED_S[1] - REFUSED_S[0]) / UNSENT_HOLD_S
    assert asked(lines, FAST, REFUSED_S[0], REFUSED_S[1]) == 0
    assert Counter(e.kind for e in trip.events if e.kind.startswith("poll_")) == {
        "poll_paused": 2,
        "poll_resumed": 2,
        "poll_unsent": 1,
        "poll_sent_again": 1,
    }

    # the answers are in the trip, and the status counts what happened
    answers = sum(1 for f in trip.frames if f.can_id == ANSWER_ID)
    assert answers == int(boot["ecu_answers"]) > 0
    poll = result.device["poll"]
    assert poll["requests"] == int(boot["transmitted"]) and poll["answers"] == answers
    assert poll["timeouts"] == poll["requests"] - answers
    assert (poll["unsent"], poll["pauses"], poll["refused"]) == (refused, 2, 0)
    assert result.device["last_error"] == "request not sent"


# On the road: between two turns of the slow requests (every 10 s and 30 s), so that the fast ones take every miss.
@pytest.mark.parametrize("mute_s", [(0, 13), (24, 26)], ids=["from the start", "on the road"])
def test_a_silence_of_a_few_seconds_pauses_and_removes_nothing(sim_trip, tmp_path, mute_s):
    """The wait for an answer (`poll.timeout`) keeps the count of silences under 5, with as few requests as the list
    has: the boost pressure is back within one wait of the engine computer's return, at its period."""
    tx = tmp_path / "tx.txt"
    options = ["--poll", "--tx-log", str(tx), "--ecu", f"{mute_s[0]}:{mute_s[1]}:{EVERY_PID}"]
    with local_nas(tmp_path / "nas") as nas:
        result: NetRun = run_net(sim_trip, tmp_path / "board", running_engine(45), nas, options=options)
    (trip,) = result.trips
    assert not [e for e in trip.events if e.kind == "signal_dropped" or e.kind.startswith("poll_")]
    start_s = trip.header.start_uptime_ms / 1000
    boost = [start_s + f.ms / 1000 for f in trip.frames if f.can_id == ANSWER_ID and f.data[1:4].hex() == "622401"]
    back = next(at for at in boost if at >= mute_s[1])
    assert back <= mute_s[1] + TIMEOUT_S + 0.2
    assert sum(1 for at in boost if back <= at < back + 5) >= 5 * FAST_PER_S
    assert result.device["poll"]["timeouts"] >= 1 and result.device["poll"]["pauses"] == 0


def definitions(folder, *changes: tuple[str, str]):
    """The project's definitions with some text of theirs changed."""
    text = (ROOT / "definitions.yaml").read_text(encoding="utf-8")
    for old, new in changes:
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    path = folder / "definitions.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_a_list_changed_on_the_nas_is_followed_at_the_next_start_and_kept(sim_trip, tmp_path):
    """The boost pressure asked every 200 ms instead of 56: the board gets the list once the engine has stopped, follows
    it at the next start without a restart of its own, and has it again after a sleep, before any network."""
    slower = definitions(tmp_path, ("period: 0.056", "period: 0.2"))
    tx = tmp_path / "tx.txt"
    options = ["--poll", "--tx-log", str(tx), "--ecu", f"0:0:{EVERY_PID}"]
    starts_s = (0, 200, 1500)
    trips = [replace(f, t_ms=f.t_ms + at * 1000) for at in starts_s for f in running_engine(20)]
    with local_nas(tmp_path / "nas", definitions=slower) as nas:
        around = [Wifi(*HOME, to_s=starts_s[2])]
        result = run_net(sim_trip, tmp_path / "board", trips, nas, around=around, options=options)
    lines = tx.read_text().splitlines()
    assert [boot["captures"] for boot in result.boots] == ["2", "1"]
    first, same_boot, next_boot = (asked(lines, FAST, at + 5, at + 15) for at in starts_s)
    assert first >= 10 * FAST_PER_S  # the list of the firmware
    assert 45 <= same_boot <= 51 and 45 <= next_boot <= 51
    plan = PollPlan.of(read_definitions(slower))
    assert result.device["plan"] == {"etag": plan.etag, "source": "nas"}


def test_a_request_that_loses_the_arbitration_goes_again_until_it_passes(sim_trip, tmp_path):
    """The board's requests have the lowest priority of the bus. A tenth of a second of it: the request goes again,
    and gets its answer. A second: it is given up, which is a silence, not a refusal, and the next ones pass."""
    for name, lost_s, silences in ("short", (20, 20.05), 0), ("long", (20, 21), 1):
        options = ["--poll", "--ecu", f"0:0:{EVERY_PID}", "--tx-lose", f"{lost_s[0]}:{lost_s[1]}"]
        with local_nas(tmp_path / name) as nas:
            result = run_net(sim_trip, tmp_path / f"board-{name}", running_engine(40), nas, options=options)
        (boot,) = result.boots
        poll = result.device["poll"]
        assert int(boot["tx_lost"]) > 1, name
        assert (poll["timeouts"], poll["unsent"], poll["pauses"]) == (silences, 0, 0), name
        assert poll["answers"] == int(boot["ecu_answers"]) == int(boot["transmitted"]), name


def test_nothing_is_asked_while_the_controller_sees_errors_and_all_is_still_recorded(sim_trip, tmp_path):
    """Error passive for a while: silent, then asking again. Off the bus: silent until the next start, which the status
    reports. The car's frames are kept all along."""
    frames = running_engine(60)
    for name, errors, asks_again in ("passive", "20:30", True), ("off", "20:0", False):
        tx = tmp_path / f"{name}.txt"
        options = ["--poll", "--tx-log", str(tx), "--ecu", f"0:0:{EVERY_PID}", "--bus-errors", errors]
        with local_nas(tmp_path / name) as nas:
            result = run_net(sim_trip, tmp_path / f"board-{name}", frames, nas, options=options)
        lines = tx.read_text().splitlines()
        assert asked(lines, "22", 10, 20) > 100 and asked(lines, "22", 20.1, 30) == 0, name
        assert (asked(lines, "22", 31, 41) > 100) == asks_again, name
        (trip,) = result.trips
        assert len(of_kind(trip.events, "bus_off")) == result.device["bus_off"] == (0 if asks_again else 1), name
        assert sum(1 for f in trip.frames if f.can_id == 0x186) == len(frames), name
