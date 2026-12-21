"""A trip replayed through the recorder of firmware/main, unchanged, built for the host (firmware/test/sim), then read
back by the NAS code: every frame the board must keep arrives, in order, at its time, in the right capture. No network
here: the archive is read back as the upload reads it (test_sim_net.py sends it over HTTP).

Real captures are replayed too when DCIPHER_SIM_TRIPS names a folder of NAS trip files (default: the key's reference
folder in the cache).
"""

from __future__ import annotations

import pytest
from simrun import (
    BOOT_MS,
    REAL_TRIPS,
    UNIX_AT_BOOT,
    BusFrame,
    archived,
    fabricated_trip,
    kept,
    long_trip,
    real_trips,
    run_trip,
)

from dcipher.infrastructure.tripformat.trip_parser import TripParser


def test_fabricated_trip_reaches_the_nas_frame_for_frame(sim_trip, tmp_path):
    frames = long_trip()
    run = run_trip(sim_trip, tmp_path / "sd", frames, time_ms=UNIX_AT_BOOT)
    c = run.counters
    assert (c["delivered"], c["missed"], c["captures"], c["rx_dropped"], c["archive_lost"]) == (
        str(len(frames)),
        "0",
        "2",
        "0",
        "0",
    )
    assert int(c["chunks"]) > 1  # several uploads' worth
    # Bus released, Wi-Fi off: asleep. The network task stops the Wi-Fi when it parks, auto_mode_park once more.
    assert c["transceiver"] == "0" and c["wifi_stops"] == "2"
    assert len(run.trips) == 2
    assert archived(run.trips) == kept(frames)
    assert all(t.mode == "listen" and t.firmware == "sim" and not t.truncated for t in run.trips)
    # The time the NAS gave, one anchor per capture: each start dated to the millisecond.
    assert [t.anchored_start for t in run.trips] == [(UNIX_AT_BOOT + t.start_uptime_ms) / 1000 for t in run.trips]
    assert all([e.kind for e in t.events] == ["time_anchor"] for t in run.trips)


def test_same_trip_same_bytes(sim_trip, tmp_path):
    """The simulation is deterministic: the same trip gives the same archive, byte for byte."""
    frames = fabricated_trip()[:3000]
    first = run_trip(sim_trip, tmp_path / "a", frames)
    second = run_trip(sim_trip, tmp_path / "b", frames)
    assert first.chunks == second.chunks and first.counters == second.counters and first.status == second.status


def test_without_microsd_the_internal_flash_records(sim_trip, tmp_path):
    frames = fabricated_trip()[:3000]
    run = run_trip(sim_trip, tmp_path / "flash", frames, sd=False)
    assert archived(run.trips) == kept(frames)
    assert '"store":"flash"' in run.status and '"sd":"absent"' in run.status


@pytest.mark.parametrize("trip_file", real_trips() or [None], ids=lambda p: p.stem if p else "absent")
def test_real_capture_reaches_the_nas_frame_for_frame(sim_trip, tmp_path, trip_file):
    if trip_file is None:
        pytest.skip(f"no real capture in {REAL_TRIPS}")
    source = TripParser.parse(trip_file.read_bytes())
    frames = [BusFrame(BOOT_MS + f.ms, f.can_id, f.data) for f in source.frames]
    run = run_trip(sim_trip, tmp_path / "real", frames)
    assert run.counters["rx_dropped"] == "0" and run.counters["archive_lost"] == "0"
    assert archived(run.trips) == kept(frames)
