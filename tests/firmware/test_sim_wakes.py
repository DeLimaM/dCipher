"""The wake-up log (tripwake.h, wake_log.c): each boot leaves a record in RTC memory, the statuses carry the ones the
NAS has not stored, and the NAS keeps one line per boot in `status/wakes.jsonl`. A boot with no network on the way
(scheduled wake-up away from home, trip that ends away) reaches the NAS with the next contact.

Times are seconds of world time.
"""

from __future__ import annotations

import json

from simrun import HOME, Wifi, local_nas, run_net
from test_sim_boot import image, later_trip, publish
from test_sim_scheduled import END_S, FRAMES, SCHEDULED_S, SILENCE_MAX_S, run_end

from dcipher.infrastructure.board.journals import WakeJournal

SLEEP_DELAY_S = 300  # TS_SLEEP_DELAY_MS
AWAY_FROM_S = END_S + SILENCE_MAX_S  # the car parked away from home after the first trip
SECOND_S = AWAY_FROM_S + SCHEDULED_S + 3600  # a trip away, after one scheduled wake-up without network
BACK_S = SECOND_S + 3600  # a trip back home


def wakes(nas) -> list[dict]:
    path = nas.store.status / "wakes.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def test_boots_without_network_reach_the_nas_with_the_next_contact(sim_trip, tmp_path):
    frames = [*FRAMES, *later_trip(SECOND_S), *later_trip(BACK_S)]
    around = [Wifi(*HOME, to_s=AWAY_FROM_S), Wifi(*HOME, from_s=BACK_S + 30)]
    with local_nas(tmp_path / "nas") as nas:
        result = run_net(sim_trip, tmp_path / "board", frames, nas, around=around, options=run_end(BACK_S + 1800))
        lines = wakes(nas)
    assert len(result.boots) >= 4
    # Every boot of the run has its line, in order, once.
    assert [w["boot"] for w in lines] == [int(b["boot_id"]) for b in result.boots]
    assert [w["seq"] for w in lines] == list(range(1, len(lines) + 1))
    first, scheduled, away, back = lines[0], lines[1], lines[2], lines[-1]
    assert first["captures"] >= 1 and first["net"] == "ok" and first["slept"] == "bus_silent"
    assert first["woke"] == "none" and first["naps"] == 0  # cold boot: no sleep before it
    # The scheduled wake-up away from home: no network, back to sleep at once; known only from the next contact.
    assert scheduled["reset"] == "sleep_scheduled" and scheduled["woke"] == "scheduled"
    assert scheduled["net"] == "no_network" and scheduled["slept"] == "scheduled_done" and scheduled["captures"] == 0
    assert scheduled["naps"] == SCHEDULED_S // 2  # 6 h of 2 s naps: separates a missed wake-up from a failed one
    assert scheduled["enter_mv"] > 0 and scheduled["min_mv"] <= scheduled["wake_mv"] and not scheduled["held"]
    assert scheduled["first_received"] == back["first_received"]  # reached the NAS with the trip back
    # The trip away: a capture, no network, asleep on the silent bus.
    assert away["woke"] == "bus" and away["captures"] >= 1 and away["net"] == "no_network"
    assert away["slept"] == "bus_silent" and away["awake_ms"] > 0
    assert 1800 < away["naps"] < 2400  # a little over an hour asleep since the scheduled wake-up
    # The trip back, as its last status showed it: its session was not over yet, nor the boot. The next boot sends it
    # complete.
    assert back["captures"] >= 1 and back["net"] == "none" and back["slept"] == "awake"
    assert result.device is not None and result.device["wakes_dropped"] == 0


def test_a_trip_that_starts_and_ends_at_home(sim_trip, tmp_path):
    """The bus wakes the board, which records, sends and sleeps; its record is complete at the scheduled wake-up."""
    second = AWAY_FROM_S + 3600
    with local_nas(tmp_path / "nas") as nas:
        end = second + SILENCE_MAX_S + SCHEDULED_S + 1800
        run_net(sim_trip, tmp_path / "board", [*FRAMES, *later_trip(second)], nas, options=run_end(end))
        trip = wakes(nas)[1]
    assert (trip["reset"], trip["woke"], trip["net"], trip["slept"]) == ("sleep_bus", "bus", "ok", "bus_silent")
    assert trip["captures"] == 1


def test_nas_without_the_log_loses_nothing(sim_trip, tmp_path, monkeypatch):
    """A NAS that does not answer `wakes_ack` (older code): the board keeps its records and sends them again."""
    received: list[list[dict]] = []
    monkeypatch.setattr(
        WakeJournal, "save", lambda self, records, stamp: received.append([r.content.values for r in records])
    )
    end = END_S + SILENCE_MAX_S + 2 * SCHEDULED_S + 600
    with local_nas(tmp_path / "nas") as nas:
        result = run_net(sim_trip, tmp_path / "board", FRAMES, nas, options=run_end(end))
    assert len(result.boots) == 3
    assert [w["seq"] for w in received[-1]] == [1, 2, 3]  # nothing acknowledged: everything sent again
    assert result.device is not None and result.device["wakes_dropped"] == 0


def test_scheduled_wake_held_back_by_the_battery_is_reported(sim_trip, tmp_path):
    """Below 12.2 V at the 6 h mark, the wake-up waits for the voltage: its record has the reason, with the lowest
    voltage."""
    low_from = END_S + SILENCE_MAX_S
    back_up = low_from + SCHEDULED_S + 1800
    battery = ["--battery", f"{low_from:g}:12100", "--battery", f"{back_up:g}:12600"]
    with local_nas(tmp_path / "nas") as nas:
        run_net(sim_trip, tmp_path / "board", FRAMES, nas, options=[*battery, *run_end(back_up + 600)])
        lines = wakes(nas)
    assert len(lines) == 2
    woken = lines[1]
    assert woken["woke"] == "scheduled" and woken["held"] and woken["min_mv"] == 12100 and woken["wake_mv"] == 12600
    assert woken["naps"] > SCHEDULED_S // 2  # asleep past the 6 h mark


def test_a_network_that_refuses_the_board_ends_the_scheduled_wake(sim_trip, tmp_path):
    """Its password was changed while the car was parked, then put back."""
    back = AWAY_FROM_S + SCHEDULED_S + 3600
    around = [Wifi(*HOME, to_s=AWAY_FROM_S), Wifi(HOME[0], "changed", from_s=AWAY_FROM_S, to_s=back)]
    with local_nas(tmp_path / "nas") as nas:
        run_net(
            sim_trip,
            tmp_path / "board",
            [*FRAMES, *later_trip(back + 60)],
            nas,
            around=[*around, Wifi(*HOME, from_s=back)],
            options=run_end(back + 1800),
        )
        scheduled = wakes(nas)[1]
    assert scheduled["woke"] == "scheduled" and scheduled["slept"] == "scheduled_done"
    assert scheduled["net"] == "wifi_failed" and scheduled["captures"] == 0


def test_a_scheduled_wake_with_too_much_to_send_ends_with_the_silent_bus(sim_trip, tmp_path):
    """The network is slow: the board is still sending when the bus has been silent for long enough."""
    back = AWAY_FROM_S + SCHEDULED_S + 3600
    with local_nas(tmp_path / "nas") as nas:
        result = run_net(
            sim_trip,
            tmp_path / "board",
            [*FRAMES, *later_trip(back)],
            nas,
            around=[Wifi(*HOME, from_s=AWAY_FROM_S)],
            per_boot=lambda n: ["--rate", "300"] if n == 1 else [],
            options=run_end(back + 1800),
        )
        scheduled = wakes(nas)[1]
    assert scheduled["woke"] == "scheduled" and scheduled["net"] == "ok" and scheduled["slept"] == "bus_silent"
    assert scheduled["awake_ms"] >= 1000 * SLEEP_DELAY_S and result.counters["unsent"] == "0"


def test_the_car_used_right_after_an_update(sim_trip, tmp_path):
    """The board restarts on its new image, and records the next trip before it has slept."""
    second, third = END_S + 200, AWAY_FROM_S + 3600
    with local_nas(tmp_path / "nas") as nas:
        publish(nas, image("sim-2"))
        frames = [*FRAMES, *later_trip(second), *later_trip(third)]
        result = run_net(sim_trip, tmp_path / "board", frames, nas, options=run_end(third + 1800))
        updated = wakes(nas)[1]
    assert int(result.boots[1]["world_ms"]) < 1000 * second
    assert (updated["reset"], updated["woke"], updated["net"]) == ("update", "none", "ok")
    assert updated["captures"] == 1 and updated["slept"] == "bus_silent" and result.counters["unsent"] == "0"


RING = 24  # TW_RING


def test_more_boots_away_than_the_ring_holds(sim_trip, tmp_path):
    """26 trips away from home, then back: the last RING records reach the NAS over several statuses, the older ones
    are counted as dropped, and the NAS keeps what it had of them."""
    away = 26
    starts = [AWAY_FROM_S + 1200 * (k + 1) for k in range(away)]
    back = starts[-1] + 1200
    frames = [*FRAMES, *(f for s in starts for f in later_trip(s)), *later_trip(back)]
    around = [Wifi(*HOME, to_s=AWAY_FROM_S), Wifi(*HOME, from_s=back + 30)]
    with local_nas(tmp_path / "nas") as nas:
        result = run_net(
            sim_trip, tmp_path / "board", frames, nas, around=around, options=run_end(back + 1800), max_boots=away + 4
        )
        lines = wakes(nas)
    total = 1 + away + 1
    assert len(result.boots) == total
    kept = list(range(total - RING + 1, total + 1))
    assert [w["seq"] for w in lines] == [1, *kept]  # the first boot's record came while it was awake, at home
    assert lines[0]["slept"] == "awake"  # its complete version was overwritten before any contact
    assert all(w["net"] == "no_network" and w["captures"] >= 1 for w in lines[1:-1])
    dropped = total - RING  # overwritten before the NAS stored their final version: the first boot's included
    assert result.device is not None and result.device["wakes_dropped"] == dropped
