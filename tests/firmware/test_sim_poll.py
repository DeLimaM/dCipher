"""Polling with an engine computer on the simulated bus (tripcore.c, auto_mode.c): a request that had answered is never
removed for the rest of the trip. The engine computer goes silent for 13 s: the requests asked
often are paused, asked every 10 s, and each goes back to its period at its first answer. A PID the engine computer
does not support is still removed. A request the CAN driver refuses is not a silence.

Times are seconds of world time.
"""

from __future__ import annotations

from collections import Counter

from simrun import BOOT_MS, BusFrame, local_nas, run_net

from dcipher.core.tripfile import TripEvent

TRIP_S = 70
MUTE_S = (20, 33)
REFUSED_S = (55, 57)
UNSUPPORTED = "01000f"  # service, identifier: PID 0x0F, asked every 2 s
ANSWER_ID = 0x7E8
PAUSE_S = 10  # TC_POLL_PAUSE_MS
UNSENT_HOLD_S = 0.5  # TC_POLL_UNSENT_HOLD_MS
FAST = "222401"  # asked every 200 ms


def running_engine() -> list[BusFrame]:
    """One capture: the engine speed frame every 10 ms, at 1 600 rpm, then 3 s with the engine stopped, as the car's
    bus goes on after the ignition is turned off: the board only polls a running engine."""
    end = BOOT_MS + TRIP_S * 1000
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
    start_s = trip.start_uptime_ms / 1000
    lines = tx.read_text().splitlines()

    # never answered: removed, and it alone
    assert [e.detail for e in of_kind(trip.events, "signal_dropped")] == [UNSUPPORTED]
    assert asked(lines, UNSUPPORTED, 0, MUTE_S[0]) == 5 and asked(lines, UNSUPPORTED, MUTE_S[0], TRIP_S) == 0

    # the silence: the requests asked at least every second are paused, none is removed. Every request waits 200 ms
    # for its answer, one at a time: the fifth silence of each comes 6 to 7 s into the silence.
    paused = {e.detail: start_s + e.ms / 1000 for e in of_kind(trip.events, "poll_paused")}
    assert set(paused) == {"01000b", "010010", "010004", "010023", "222401", "222402"}
    assert all(MUTE_S[0] + 5 < at < MUTE_S[0] + 8 for at in paused.values())
    assert asked(lines, FAST, paused[FAST], MUTE_S[1]) == 0  # no longer several times per second

    # the engine computer answers again: each paused request resumes at its next try, 10 s after its pause
    resumed = {e.detail[:6]: e for e in of_kind(trip.events, "poll_resumed")}
    assert set(resumed) == set(paused)
    for request, event in resumed.items():
        at = start_s + event.ms / 1000
        assert MUTE_S[1] <= at < paused[request] + PAUSE_S + 0.1
        silent = int.from_bytes(bytes.fromhex(event.detail[6:]), "little")
        assert silent == 5 and asked(lines, request, paused[request], at) == 1  # the one that got its answer
    back = max(start_s + e.ms / 1000 for e in resumed.values())
    before = asked(lines, FAST, 10, 15)
    assert before >= 20 and abs(asked(lines, FAST, back + 1, back + 6) - before) <= 2  # its period again

    # the CAN driver refuses the requests for 2 s: noted once, no silence counted, then the number refused
    (unsent,) = of_kind(trip.events, "poll_unsent")
    (again,) = of_kind(trip.events, "poll_sent_again")
    refused = int.from_bytes(bytes.fromhex(again.detail[6:]), "little")
    assert REFUSED_S[0] <= start_s + unsent.ms / 1000 < REFUSED_S[0] + 1
    assert REFUSED_S[1] <= start_s + again.ms / 1000 < REFUSED_S[1] + 1
    assert refused == int(boot["tx_refused"]) == (REFUSED_S[1] - REFUSED_S[0]) / UNSENT_HOLD_S
    assert asked(lines, FAST, REFUSED_S[0], REFUSED_S[1]) == 0
    assert Counter(e.kind for e in trip.events if e.kind.startswith("poll_")) == {
        "poll_paused": 6,
        "poll_resumed": 6,
        "poll_unsent": 1,
        "poll_sent_again": 1,
    }

    # the answers are in the trip, and the status counts what happened
    answers = sum(1 for f in trip.frames if f.can_id == ANSWER_ID)
    assert answers == int(boot["ecu_answers"]) > 0
    poll = result.device["poll"]
    assert poll["requests"] == int(boot["transmitted"]) and poll["answers"] == answers
    assert poll["timeouts"] == poll["requests"] - answers
    assert (poll["unsent"], poll["pauses"], poll["refused"]) == (refused, 6, 0)
    assert result.device["last_error"] == "request not sent"
