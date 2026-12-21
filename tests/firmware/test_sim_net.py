"""The board's network task, unchanged (firmware/main/auto_net.c, board_tunnel.c), uploads a trip to the NAS's reception
service, unchanged, running on the laptop: over the simulated Wi-Fi and Tailscale tunnel (firmware/test/sim/sim_net.c),
with real HTTP. Networks that come and go, a NAS that is down, an upload cut: what the NAS ends up with is the trip,
frame for frame, each at its millisecond.

Times are seconds of the board's uptime. The fabricated trip's bus falls silent at END_S; the board then sleeps after
TS_SLEEP_DELAY_MS of silence, later if work for the NAS holds it (TS_HOLD_MAX_MS of silence in all).
"""

from __future__ import annotations

import pytest
from simrun import (
    HOME,
    NAS_AT_BOOT,
    Wifi,
    archived,
    fabricated_trip,
    kept,
    local_nas,
    long_trip,
    run_net,
)

FRAMES = fabricated_trip()
END_S = FRAMES[-1].t_ms / 1000
LONG = long_trip()  # several uploads
LONG_END_S = LONG[-1].t_ms / 1000
SLEEP_DELAY_S = 300  # TS_SLEEP_DELAY_MS
SILENCE_MAX_S = 900  # TS_SLEEP_DELAY_MS + TS_HOLD_MAX_MS
# TS_READ_PERIOD_MS: silence is seen at the first reading after the last frame, sleep decided at a later reading.
LATE_S = 2 * 3


def run(sim_trip, tmp_path, frames=FRAMES, **kwargs):
    with local_nas(tmp_path / "nas") as nas:
        return run_net(sim_trip, tmp_path / "board", frames, nas, **kwargs)


def assert_everything_at_the_nas(result, frames=FRAMES):
    c = result.counters
    assert (c["unsent"], c["archive_lost"], c["rx_dropped"]) == ("0", "0", "0")
    assert archived(result.trips) == kept(frames)
    assert result.device is not None and result.device["archive"]["unsent"] == 0  # the last status says so
    assert result.device["archive_uploads_ok"] == int(c["uploads_ok"])


def test_trip_uploaded_over_http_reaches_the_nas_frame_for_frame(sim_trip, tmp_path):
    result = run(sim_trip, tmp_path, LONG)
    c = result.counters
    assert_everything_at_the_nas(result, LONG)
    assert int(c["uploads_ok"]) > 1 and c["uploads_failed"] == "0" and c["last_error"] == ""
    assert int(c["archive_sectors"]) == result.archive["written"]  # each sector sent once
    # Compressed on the way: random payloads here, about half the size (real bus data shrinks about threefold).
    assert int(c["archive_bytes"]) < int(c["archive_sectors"]) * 4096 * 2 // 3
    assert result.device["ssid"] == "home"
    # The image flashed over USB runs from erased otadata: nothing to confirm (test_sim_boot.py confirms an update).
    assert (c["confirmed"], c["slot"], c["warm"]) == ("0", "0", "0")
    # The time comes from the NAS (/api/health), whose clock is NAS_AT_BOOT at the board's boot: late by the time its
    # answer took to come back (ROUND_TRIP_MS of sim_net.c), to the ms (float rounding on the NAS's side).
    assert c["time_known"] == "1" and abs(int(c["time_offset_ms"]) - (NAS_AT_BOOT * 1000 - 100)) <= 1
    # Nothing left to send: asleep after the plain sleep delay.
    assert LONG_END_S + SLEEP_DELAY_S <= float(c["asleep_s"]) <= LONG_END_S + SLEEP_DELAY_S + LATE_S
    assert c["wifi_stops"] == "2"


def test_same_trip_same_bytes_at_the_nas(sim_trip, tmp_path):
    first = run(sim_trip, tmp_path / "a")
    second = run(sim_trip, tmp_path / "b")
    assert first.trip_files == second.trip_files and first.counters == second.counters


def test_no_known_network_then_one_appears(sim_trip, tmp_path):
    """Only a network the board does not know at first; its own appears 90 s after the bus fell silent."""
    result = run(sim_trip, tmp_path, around=[Wifi("cafe", "cafe-password"), Wifi(*HOME, from_s=END_S + 90)])
    c = result.counters
    assert_everything_at_the_nas(result)
    assert c["joins"] == "1" and c["join_failures"] == "0" and result.device["ssid"] == "home"
    assert int(c["scans"]) > 3  # the board kept looking


def test_network_appearing_after_sleep_leaves_the_archive_for_the_next_wake(sim_trip, tmp_path):
    """No known network reached: nothing holds sleep, the archive waits whole on the card."""
    result = run(sim_trip, tmp_path, around=[Wifi(*HOME, from_s=END_S + SLEEP_DELAY_S + 60)])
    c = result.counters
    assert c["requests"] == "0" and c["joins"] == "0" and result.device is None and result.trips == []
    assert c["archive_lost"] == "0" and int(c["unsent"]) == int(result.archive["written"]) > 0
    assert END_S + SLEEP_DELAY_S <= float(c["asleep_s"]) <= END_S + SLEEP_DELAY_S + LATE_S


def test_nas_down_then_back(sim_trip, tmp_path):
    """The NAS refuses connections from boot until a minute after the bus fell silent; the board tries again. The
    failure stops at the tunnel's probe of the NAS's port, before any HTTP request."""
    back_s = END_S + 60
    result = run(sim_trip, tmp_path, nas_down=[(0, back_s)])
    c = result.counters
    assert_everything_at_the_nas(result)
    assert result.device["uptime_ms"] > back_s * 1000  # the last status went once the NAS was back
    assert c["refused"] == "0" and c["last_error"].startswith("Tailscale: no tunnel")


def test_nas_down_in_the_middle_of_an_upload(sim_trip, tmp_path):
    """The NAS stops answering 21 s after the bus fell silent, in the middle of the upload (20 kB/s), for a minute:
    LINK_MAX_FAILS failed attempts end the session, a later one sends the rest."""
    down_s, back_s = END_S + 21, END_S + 81
    result = run(sim_trip, tmp_path, nas_down=[(down_s, back_s)], rate=20_000)
    c = result.counters
    assert_everything_at_the_nas(result)
    assert c["uploads_failed"] == "5" and int(c["refused"]) > 0 and c["last_error"] == "upload interrupted"
    assert result.device["uptime_ms"] > back_s * 1000


def test_nas_down_beyond_the_sleep_limit(sim_trip, tmp_path):
    """The NAS never comes back: the archive left to send holds sleep up to the limit, then the board sleeps with it."""
    result = run(sim_trip, tmp_path, nas_down=[(0, 10_000)])
    c = result.counters
    assert c["archive_lost"] == "0" and int(c["unsent"]) == int(result.archive["written"]) > 0
    assert result.trips == [] and c["health"] == "0"
    assert END_S + SILENCE_MAX_S <= float(c["asleep_s"]) <= END_S + SILENCE_MAX_S + LATE_S


def test_upload_cut_then_resumed(sim_trip, tmp_path):
    """The second archive upload loses its link 10 000 bytes into its body: sent again, nothing doubled at the NAS."""
    result = run(sim_trip, tmp_path, LONG, cut=(2, 10_000))
    c = result.counters
    assert_everything_at_the_nas(result, LONG)
    assert (c["cut"], c["uploads_failed"]) == ("1", "1")
    assert int(c["archive"]) == int(c["uploads_ok"]) + 1
    assert result.device["archive_uploads_failed"] == 1


@pytest.mark.parametrize("lost_after_s", [17, 23], ids=["during-tunnel", "during-upload"])
def test_link_lost_then_back(sim_trip, tmp_path, lost_after_s):
    """The home network disappears after the bus fell silent (during the tunnel setup, or in the middle of an upload
    at 20 kB/s), and comes back a minute after it."""
    around = [Wifi(*HOME, to_s=END_S + lost_after_s), Wifi(*HOME, from_s=END_S + 60)]
    result = run(sim_trip, tmp_path, around=around, rate=20_000)
    c = result.counters
    assert_everything_at_the_nas(result)
    assert c["drops"] == "1" and int(c["joins"]) >= 2
    if lost_after_s == 23:
        assert c["uploads_failed"] == "1" and c["last_error"] == "archive: upload cut"


def test_microsd_failing_mid_trip_the_internal_flash_takes_over(sim_trip, tmp_path):
    result = run(sim_trip, tmp_path, options=["--sd-fail", "20"])
    c, archive = result.counters, result.archive
    assert (archive["store"], archive["sd"], archive["epoch"]) == ("flash", "failed", 1)
    assert (c["unsent"], c["rx_dropped"], c["uploads_failed"]) == ("0", "0", "0")
    # what the dead card held is gone, and the sectors of its failed writes (MAX_WRITE_FAILS); from then on the
    # internal flash records and the NAS gets the rest of the trip frame for frame
    expected, got = kept(FRAMES), archived(result.trips)
    assert got == expected[len(expected) - len(got) :]
    assert 20_000 < got[0][0] < 25_000 and len(got) > len(expected) // 2


def test_raw_chunks_to_a_nas_that_does_not_offer_compression(sim_trip, tmp_path):
    """A NAS whose health reply does not offer compressed chunks (one rolled back to an older version) gets the
    sectors raw, all of them, without a single refusal."""
    result = run(sim_trip, tmp_path, LONG, options=["--old-nas"])
    c = result.counters
    assert_everything_at_the_nas(result, LONG)
    assert c["uploads_failed"] == "0" and c["last_error"] == ""
    assert int(c["archive_bytes"]) == int(c["archive_sectors"]) * 4096
    assert result.device["upload"]["plain"] is True


def test_upload_reported_in_the_status(sim_trip, tmp_path):
    """The status says what the uploads read from the archive and put on the link, and the time they took."""
    result = run(sim_trip, tmp_path, LONG)
    upload, c = result.device["upload"], result.counters
    assert upload["plain"] is False
    assert upload["raw_kb"] == int(c["archive_sectors"]) * 4
    assert upload["sent_kb"] == int(c["archive_bytes"]) // 1024
    assert upload["put_ms"] > 0 and upload["stack_free"] >= 0


def test_compressed_chunk_refused_then_sent_raw(sim_trip, tmp_path):
    """The NAS refuses the first compressed chunk (it reaches it damaged): the same sectors go again raw right away,
    the rest of the boot too, and nothing is missing at the NAS."""
    result = run(sim_trip, tmp_path, LONG, options=["--spoil-deflate"])
    c = result.counters
    assert_everything_at_the_nas(result, LONG)
    assert c["uploads_failed"] == "1" and c["last_error"] == "compressed archive refused by the NAS"
    assert int(c["archive"]) == int(c["uploads_ok"]) + 1  # one refused, none waiting the 10 min of a refusal
    assert int(c["archive_bytes"]) == int(c["archive_sectors"]) * 4096
    assert result.device["upload"]["plain"] is True
