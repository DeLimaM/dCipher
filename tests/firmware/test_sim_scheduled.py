"""The scheduled wake-up (tripsleep.c, tripstate.c, sleep_mode.c): after 6 h asleep the board restarts on its own, the
network task looks for an update and sends what is left, and the board sleeps again as soon as that pass is over,
without waiting for the 5 min of silent bus. The bus stays silent: nothing is transmitted, no trip appears at the NAS.

Times are seconds of world time; --end lets the board sleep on, scheduled wake-ups included, until then.
"""

from __future__ import annotations

from simrun import HOME, Wifi, fabricated_trip, local_nas, run_net
from test_sim_boot import image, later_trip, publish

FRAMES = fabricated_trip()
END_S = FRAMES[-1].t_ms / 1000
SCHEDULED_S = 6 * 3600  # TS_SCHEDULED_MS
SILENCE_MAX_S = 900  # TS_SLEEP_DELAY_MS + TS_HOLD_MAX_MS
RUN_END_S = END_S + SILENCE_MAX_S + 2 * SCHEDULED_S + 600  # two scheduled wake-ups after the trip
QUICK_S = 60  # a scheduled wake-up with nothing to do sleeps again well before the usual 300 s


def run_end(end_s: float = RUN_END_S) -> list[str]:
    return ["--end", f"{end_s:g}"]


def assert_silent_wake(boot: dict[str, str]) -> None:
    """A scheduled wake-up: no frame received, none transmitted, no capture."""
    assert boot["woken_by"] == "scheduled" and boot["captures"] == "0" and boot["transmitted"] == "0"
    assert boot["recorded"] == "0"


def test_scheduled_wake_reaches_the_nas_then_sleeps_at_once(sim_trip, tmp_path):
    with local_nas(tmp_path / "nas") as nas:
        result = run_net(sim_trip, tmp_path / "board", FRAMES, nas, options=run_end())
    first, *woken = result.boots
    assert first["end"] == "restart" and int(first["captures"]) > 0 and len(woken) == 2
    asleep_ms = int(float(first["asleep_s"]) * 1000)
    assert int(woken[0]["world_ms"]) == asleep_ms + SCHEDULED_S * 1000  # 6 h asleep, measured by the clock
    for boot in woken:
        assert_silent_wake(boot)
        assert int(boot["requests"]) > 0 and float(boot["asleep_s"]) < QUICK_S
    assert result.device["reset"] == "sleep_scheduled" and result.device["sleep"]["reason"] == 3  # REASON_SCHEDULED
    assert result.device["phase"] == "scheduled" and result.device["frames"] == 0
    assert {t.header.boot_id for t in result.trips} == {int(first["boot_id"])}  # no empty trip from the wake-ups
    assert result.counters["unsent"] == "0"


def test_scheduled_wake_without_network_sleeps_after_one_scan(sim_trip, tmp_path):
    away = [Wifi(*HOME, to_s=END_S + SILENCE_MAX_S)]  # the car parked away from home after the trip
    with local_nas(tmp_path / "nas") as nas:
        result = run_net(sim_trip, tmp_path / "board", FRAMES, nas, around=away, options=run_end())
    first, *woken = result.boots
    assert first["end"] == "restart" and len(woken) == 2
    for boot in woken:
        assert_silent_wake(boot)
        assert boot["requests"] == "0" and int(boot["scans"]) >= 1 and float(boot["asleep_s"]) < QUICK_S


def test_no_scheduled_wake_below_12_2_volts(sim_trip, tmp_path):
    low = ["--battery", f"{END_S + SILENCE_MAX_S:g}:12100"]  # TS_SCHEDULED_MIN_MV is 12 200
    with local_nas(tmp_path / "nas") as nas:
        result = run_net(sim_trip, tmp_path / "board", FRAMES, nas, options=[*low, *run_end()])
    (only,) = result.boots
    assert only["end"] == "asleep" and int(only["naps"]) > SCHEDULED_S // 2  # asleep through the 6 h mark


def test_update_published_while_asleep_installed_on_the_scheduled_wake(sim_trip, tmp_path):
    with local_nas(tmp_path / "nas") as nas:

        def publish_after_the_trip(boot: int) -> list[str]:
            if boot == 1:
                publish(nas, image("sim-2"))
            return []

        result = run_net(sim_trip, tmp_path / "board", FRAMES, nas, options=run_end(), per_boot=publish_after_the_trip)
    first, woken, updated, *_ = result.boots
    assert first["version"] == "sim" and first["end"] == "restart"
    assert woken["woken_by"] == "scheduled" and woken["installed"] == "1" and woken["end"] == "restart"
    assert updated["version"] == "sim-2" and updated["confirmed"] == "1"
    # the restart on the new image is not a scheduled wake-up: the usual delay of silent bus, once per update
    assert 300 <= float(updated["asleep_s"]) < 300 + QUICK_S
    assert_silent_wake(woken)
    assert {t.header.boot_id for t in result.trips} == {int(first["boot_id"])}


def test_bus_talking_during_a_scheduled_wake_makes_it_an_ordinary_one(sim_trip, tmp_path):
    """The car is used while the board is awake on schedule: the capture runs, then the usual delay of silent bus."""
    with local_nas(tmp_path / "nas-probe") as nas:
        one_wake = run_end(END_S + SILENCE_MAX_S + SCHEDULED_S + 60)
        probe = run_net(sim_trip, tmp_path / "probe", FRAMES, nas, options=one_wake)
    wake_s = int(probe.boots[1]["world_ms"]) / 1000
    frames = FRAMES + later_trip(wake_s + 3)  # within the seconds the scheduled wake-up lasts
    with local_nas(tmp_path / "nas") as nas:
        result = run_net(sim_trip, tmp_path / "board", frames, nas, options=run_end(wake_s + 3600))
    first, woken = result.boots
    assert woken["woken_by"] == "scheduled" and int(woken["captures"]) > 0 and woken["end"] == "asleep"
    assert float(woken["asleep_s"]) >= 3 + 20 + 300  # the trip (20 s), then 5 min of silent bus
    assert {t.header.boot_id for t in result.trips} == {int(first["boot_id"]), int(woken["boot_id"])}
    assert result.device["phase"] == "idle" and result.counters["unsent"] == "0"


def test_polling_board_transmits_during_the_trip_and_never_on_a_scheduled_wake(sim_trip, tmp_path):
    """The board in service polls the engine computer during captures: the requests go out on the trip, and the
    scheduled wake-ups, with the bus silent, transmit nothing (they must not wake the car)."""
    tx = tmp_path / "tx.txt"
    options = ["--poll", "--tx-log", str(tx), *run_end()]
    with local_nas(tmp_path / "nas") as nas:
        result = run_net(sim_trip, tmp_path / "board", FRAMES, nas, options=options)
    first, *woken = result.boots
    assert int(first["transmitted"]) > 0 and len(woken) == 2
    for boot in woken:
        assert_silent_wake(boot)
    assert result.device["mode"] == "poll"


def first_wake_s(sim_trip, tmp_path, nas_down=()) -> float:
    """World time (s) of the first scheduled wake-up after the trip, from a run cut just after it."""
    with local_nas(tmp_path / "nas-probe") as nas:
        one_wake = run_end(END_S + SILENCE_MAX_S + SCHEDULED_S + 60)
        probe = run_net(sim_trip, tmp_path / "probe", FRAMES, nas, nas_down=nas_down, options=one_wake)
    return int(probe.boots[1]["world_ms"]) / 1000


def run_nas_back_after_first_session(sim_trip, tmp_path, per_boot=None):
    """The NAS is down from the end of the trip to just after the first session of the scheduled wake-up: the trip
    waits on the board, and the wake-up's second attempt (once the network is back from aside) sends it."""
    wake_s = first_wake_s(sim_trip, tmp_path, nas_down=[(END_S, 10 * SCHEDULED_S)])
    with local_nas(tmp_path / "nas") as nas:
        result = run_net(
            sim_trip,
            tmp_path / "board",
            FRAMES,
            nas,
            nas_down=[(END_S, wake_s + 30)],
            options=run_end(wake_s + 3600),
            per_boot=(lambda boot: per_boot(nas, boot)) if per_boot else None,
        )
    first, woken, *_ = result.boots
    assert first["end"] == "restart" and int(first["uploads_ok"]) == 0
    assert woken["woken_by"] == "scheduled" and int(woken["world_ms"]) == int(wake_s * 1000)
    assert int(woken["tunnels"]) == 2 and woken["last_error"] != "" and int(woken["uploads_ok"]) > 0  # 2nd session
    assert_silent_wake(woken)
    assert {t.header.boot_id for t in result.trips} == {int(first["boot_id"])}
    return result


def test_second_session_of_a_scheduled_wake_posts_its_status_before_sleep(sim_trip, tmp_path):
    """Once the archive is sent, the wake-up still posts its final status (nothing waiting) before sleeping: the
    failed first session does not end the wake-up's pass."""
    result = run_nas_back_after_first_session(sim_trip, tmp_path)
    assert result.boots[1]["end"] == "asleep" and result.counters["unsent"] == "0"
    assert result.device["archive"]["unsent"] == 0 and "state" not in result.device
    assert result.device["reset"] == "sleep_scheduled"


def test_second_session_of_a_scheduled_wake_installs_the_published_image(sim_trip, tmp_path):
    def publish_after_the_trip(nas, boot: int) -> list[str]:
        if boot == 1:
            publish(nas, image("sim-2"))
        return []

    result = run_nas_back_after_first_session(sim_trip, tmp_path, publish_after_the_trip)
    woken, updated = result.boots[1], result.boots[2]
    assert woken["installed"] == "1" and woken["end"] == "restart" and updated["version"] == "sim-2"


def test_failed_scan_on_a_scheduled_wake_is_tried_again(sim_trip, tmp_path):
    """The Wi-Fi driver fails the first scan of the wake-up: not taken for "no network", the next scan reaches the
    NAS."""
    wake_s = first_wake_s(sim_trip, tmp_path)
    fail = ["--scan-fail", f"{wake_s:g}:{wake_s + 10:g}"]
    with local_nas(tmp_path / "nas") as nas:
        result = run_net(sim_trip, tmp_path / "board", FRAMES, nas, options=[*fail, *run_end(wake_s + 3600)])
    woken = result.boots[1]
    assert_silent_wake(woken)
    assert int(woken["scan_failures"]) >= 1 and int(woken["requests"]) > 0
    assert float(woken["asleep_s"]) < QUICK_S
    assert result.device["reset"] == "sleep_scheduled"


def test_scans_failing_through_a_scheduled_wake_end_with_the_silent_bus(sim_trip, tmp_path):
    """Every scan of the wake-up fails: the board sleeps after the usual 5 min of silent bus, not before."""
    wake_s = first_wake_s(sim_trip, tmp_path)
    fail = ["--scan-fail", f"{wake_s:g}:{wake_s + 3600:g}"]
    with local_nas(tmp_path / "nas") as nas:
        result = run_net(sim_trip, tmp_path / "board", FRAMES, nas, options=[*fail, *run_end(wake_s + 3600)])
    woken = result.boots[1]
    assert_silent_wake(woken)
    assert woken["requests"] == "0" and int(woken["scan_failures"]) >= 2 and woken["end"] == "asleep"
    assert 300 <= float(woken["asleep_s"]) < 300 + QUICK_S
