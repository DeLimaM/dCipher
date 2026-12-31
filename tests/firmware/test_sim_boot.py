"""The board across its boots (firmware/test/sim/sim_boot.c): sleep_mode.c, ota.c and reset_info.c unchanged, the
program started again at each restart with what a real board keeps (RTC memory, NVS, microSD, otadata and its two
application slots). Sleep that ends on bus activity, an update installed then confirmed, an update rolled back by the
bootloader, a power cut in the middle of a capture: what the NAS ends up with is every frame the board received.

Times are seconds of world time: the bus, the networks and the NAS's clock go on while the board restarts.
"""

from __future__ import annotations

import struct

from simrun import (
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

FRAMES = fabricated_trip()
END_S = FRAMES[-1].t_ms / 1000
SILENCE_MAX_S = 900  # TS_SLEEP_DELAY_MS + TS_HOLD_MAX_MS
WAKE_S = END_S + SILENCE_MAX_S + 600  # the car is used again, the board long asleep
SIGNATURE = b"dcipher-sim-signed"  # SIM_SIGNATURE of sim_hw.h
OTA_VALID = str(2)  # ESP_OTA_IMG_VALID


def later_trip(start_s: float) -> list[BusFrame]:
    """A second, short trip on the same bus, from `start_s`."""
    start = int(start_s * 1000)
    return [BusFrame(t, 0x186, (1600 * 8).to_bytes(2, "big") + bytes(6)) for t in range(start, start + 20_000, 10)]


def image(version: str, *, signed: bool = True) -> bytes:
    """An ESP32 application image as the NAS reads it (`parse_firmware`): magic, then esp_app_desc_t at byte 32."""
    desc = struct.pack("<II8x32s32s16s16s32s32s", 0xABCD5432, 0, version.encode(), b"slcan_bridge", b"", b"", b"", b"")
    return bytes([0xE9]) + bytes(31) + desc + bytes(8192) + (SIGNATURE if signed else b"")


def publish(nas, data: bytes) -> None:
    folder = nas.store.root / "firmware"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "dcipher.bin").write_bytes(data)


def assert_every_frame_but_the_wake_one_at_the_nas(result, frames):
    """The board received every frame but the first of the later trip, which woke it (lost while it restarts), and the
    NAS has all of them."""
    wake = len(FRAMES)
    assert delivered(frames, result.boots) == frames[:wake] + frames[wake + 1 :]
    assert archived(result.trips, result.boots) == kept(delivered(frames, result.boots))
    assert result.counters["unsent"] == "0" and result.device["archive"]["unsent"] == 0


def test_left_to_send_at_the_sleep_limit_sent_after_the_bus_wakes_the_board(sim_trip, tmp_path):
    """The NAS does not answer until the car is used again: the archive held sleep up to the limit, then the board
    slept with it. The next trip's first frame wakes it (transceiver), it restarts and sends both trips."""
    frames = FRAMES + later_trip(WAKE_S)
    with local_nas(tmp_path / "nas") as nas:
        result = run_net(sim_trip, tmp_path / "board", frames, nas, nas_down=[(0, WAKE_S)])
    first, second = result.boots
    assert (first["end"], second["end"]) == ("restart", "asleep")
    assert first["unsent"] == "-" and first["requests"] == "0" and int(first["missed"]) >= 1  # the frame that woke it
    assert END_S + SILENCE_MAX_S <= float(first["asleep_s"]) <= END_S + SILENCE_MAX_S + 6
    assert second["warm"] == "1" and int(second["world_ms"]) == int(WAKE_S * 1000)
    assert result.device["reset"] == "sleep_bus" and result.device["sleep"]["reason"] == 2  # REASON_BUS
    assert_every_frame_but_the_wake_one_at_the_nas(result, frames)
    assert {t.header.boot_id for t in result.trips} == {int(first["boot_id"]), int(second["boot_id"])}


def test_update_installed_after_the_upload_then_confirmed(sim_trip, tmp_path):
    """The NAS publishes sim-2: once the archive is sent, the board installs it into the other slot and restarts on it;
    the new image confirms itself when the NAS accepts its token."""
    with local_nas(tmp_path / "nas") as nas:
        publish(nas, image("sim-2"))
        result = run_net(sim_trip, tmp_path / "board", FRAMES, nas)
    first, second = result.boots
    assert (first["end"], first["installed"], first["version"], first["slot"]) == ("restart", "1", "sim", "0")
    assert (second["version"], second["slot"], second["confirmed"], second["ota_state"]) == (
        "sim-2",
        "1",
        "1",
        OTA_VALID,
    )
    assert second["warm"] == "1" and second["installed"] == "0"  # the image it runs is the one served: nothing to do
    assert result.device["reset"] == "update"
    assert result.device["ota"] == {"pending": False, "offered": False, "rejected": "", "last": "current"}
    assert archived(result.trips, result.boots) == kept(FRAMES)


def test_update_never_confirmed_rolled_back_and_not_installed_again(sim_trip, tmp_path):
    """sim-2 is installed, but the NAS is down for the whole boot that follows: the image never confirms itself, the
    board sleeps, and the bootloader goes back to sim when the next trip wakes it. The NAS still serves sim-2: the board
    does not install it again."""
    frames = FRAMES + later_trip(WAKE_S)
    with local_nas(tmp_path / "nas") as nas:
        publish(nas, image("sim-2"))
        result = run_net(
            sim_trip, tmp_path / "board", frames, nas, per_boot=lambda n: ["--nas-down", "0:-"] if n == 1 else []
        )
    first, second, third = result.boots
    assert (first["installed"], second["version"], second["confirmed"], second["requests"]) == ("1", "sim-2", "0", "0")
    assert (third["version"], third["slot"], third["rollbacks"], third["installed"]) == ("sim", "0", "1", "0")
    assert result.device["ota"]["rejected"] == "sim-2" and result.device["ota"]["last"] == "rejected"
    assert result.device["reset"] == "sleep_bus"
    assert_every_frame_but_the_wake_one_at_the_nas(result, frames)


def test_image_with_a_bad_signature_refused_and_not_tried_again_this_boot(sim_trip, tmp_path):
    with local_nas(tmp_path / "nas") as nas:
        publish(nas, image("sim-2", signed=False))
        result = run_net(sim_trip, tmp_path / "board", FRAMES, nas)
    (only,) = result.boots
    assert (only["images_refused"], only["installed"], only["version"]) == ("1", "0", "sim")
    assert result.device["ota"]["last"] == "image refused"
    assert archived(result.trips, result.boots) == kept(FRAMES)


def test_power_cut_in_the_middle_of_a_capture(sim_trip, tmp_path):
    """Power lost 20 s into the first capture, back 5 s later with the car still running: the board boots cold (RTC
    memory lost), records the rest, and sends everything. Of the first boot, what had not reached the card is lost,
    and only that: the frames at the NAS are a start of what it received, then every frame of the second boot."""
    with local_nas(tmp_path / "nas") as nas:
        result = run_net(
            sim_trip, tmp_path / "board", FRAMES, nas, per_boot=lambda n: ["--power-cut", "20:5"] if n == 0 else []
        )
    first, second = result.boots
    assert (first["end"], second["end"], second["warm"]) == ("power_cut", "asleep", "0")
    assert result.device["reset"] == "poweron"
    # The board listened until the power went, and again from the moment it came back (code takes no virtual time).
    cut_ms, back_ms = float(first["sim_s"]) * 1000, int(second["world_ms"])
    assert 20_000 <= cut_ms < back_ms == cut_ms + 5_000
    assert delivered(FRAMES, [first]) == [f for f in FRAMES if f.t_ms <= cut_ms]
    assert delivered(FRAMES, [second]) == [f for f in FRAMES if f.t_ms > back_ms]
    before = kept(delivered(FRAMES, [first]))
    after = kept(delivered(FRAMES, [second]))
    got = archived(result.trips, result.boots)
    assert got[len(got) - len(after) :] == after
    saved = got[: len(got) - len(after)]
    assert 0 < len(saved) < len(before) and saved == before[: len(saved)]
    assert result.counters["unsent"] == "0"


SLEEP_DELAY_S = 300  # TS_SLEEP_DELAY_MS
READ_PERIOD_S = 3  # TS_READ_PERIOD_MS
NAP_S = 2  # TS_NAP_MS


def test_the_voltage_wakes_the_board_once(sim_trip, tmp_path):
    rise_s = END_S + 400  # the board asleep, a charger or the engine lifts the battery
    still_s = rise_s + 800  # still high long after: the run goes on, the board must not wake again
    options = ["--battery", f"{rise_s:g}:13800", "--battery", f"{still_s:g}:13900"]
    with local_nas(tmp_path / "nas") as nas:
        result = run_net(sim_trip, tmp_path / "board", FRAMES, nas, options=options)
    first, second = result.boots
    assert (first["end"], second["end"]) == ("restart", "asleep")
    # woken within a nap and the confirmation, not by the bus (none left)
    assert second["woken_by"] == "voltage" and second["delivered"] == "0"
    assert rise_s * 1000 <= int(second["world_ms"]) <= (rise_s + 2 * NAP_S) * 1000
    # still above the threshold, the board sleeps again after the silence and stays asleep through many naps
    assert float(second["asleep_s"]) >= SLEEP_DELAY_S
    asleep_until_s = still_s - (int(second["world_ms"]) / 1000 + float(second["asleep_s"]))
    assert int(second["naps"]) >= asleep_until_s / NAP_S > 100
    assert archived(result.trips, result.boots) == kept(FRAMES)


def test_the_battery_guard_puts_the_board_to_sleep_with_the_bus_talking(sim_trip, tmp_path):
    """The battery below 11.5 V for 5 min: the board sleeps although the bus talks, the bus no longer wakes it, the
    voltage back up does."""
    frames = [BusFrame(t, 0x186, (1600 * 8).to_bytes(2, "big") + bytes(6)) for t in range(1000, 900_000, 50)]
    low_s, back_s = 60, 600
    out = tmp_path / "out"
    out.mkdir()
    options = ["--out", str(out), "--battery", f"{low_s}:11000", "--battery", f"{back_s}:13800"]
    boots = boots_of(simulate(sim_trip, tmp_path / "board", frames, options))
    guarded, woken = boots
    assert (guarded["end"], woken["end"]) == ("restart", "asleep")
    assert low_s + SLEEP_DELAY_S <= float(guarded["asleep_s"]) <= low_s + SLEEP_DELAY_S + READ_PERIOD_S
    assert int(guarded["missed"]) > 0  # the bus went on talking, unheard
    assert woken["woken_by"] == "voltage"
    assert back_s * 1000 <= int(woken["world_ms"]) <= (back_s + 2 * NAP_S) * 1000
    # each capture, read back from the archive, holds what its boot received (no network here: the guard's capture,
    # never sent before the sleep, reaches the NAS without a date, and this bus has no vehicle clock frame)
    trips, _ = stored_captures(out, tmp_path / "nas")
    assert archived(trips, boots) == kept(delivered(frames, boots))
