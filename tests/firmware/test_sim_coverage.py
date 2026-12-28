"""Share of firmware/main the simulated firmware runs, every file of main/ counted, those it does not build at 0 %.

Runs its own scenarios, with and without network: the share does not depend on which other tests ran. The floor is a
ratchet: raised to the measured share, rounded down, whenever the simulation builds more of main/.
"""

from __future__ import annotations

import shutil

from simrun import (
    BUILD,
    HOME,
    ROOT,
    UNIX_AT_BOOT,
    BusFrame,
    Wifi,
    fabricated_trip,
    firmware_tool,
    local_nas,
    run_net,
    run_trip,
    simulate,
)
from test_sim_boot import WAKE_S, image, later_trip, publish
from test_sim_poll import definitions
from test_sim_stopstart import SINGLE, car
from test_sim_usb import BRIDGE_VALUE, bridge_session, service_session

MIN_MAIN_SHARE = 76.0
BUILT = {
    "archive.c",
    "auto_config.c",
    "auto_mode.c",
    "auto_net.c",
    "board_can.c",
    "board_net.c",
    "board_ota.c",
    "board_settings.c",
    "board_storage.c",
    "board_sys.c",
    "board_tunnel.c",
    "board_usb.c",
    "cpu_load.c",
    "machine.c",
    "main.c",
    "medianav_key.c",
    "nas_config.c",
    "ota.c",
    "poll_plan.c",
    "reset_info.c",
    "sleep_mode.c",
    "usb_service.c",
    "wake_log.c",
}


def test_share_of_firmware_main_run(sim_trip, tmp_path, monkeypatch):
    # The counts go beside a copy of what gcov reads: the tests running at the same time add nothing to them.
    monkeypatch.setenv("GCOV_PREFIX", str(tmp_path / "counts"))
    counts = tmp_path / "counts" / (BUILD / "main").relative_to("/")
    shutil.copytree(BUILD / "main", counts, ignore=shutil.ignore_patterns("*.gcda", "*.o"))
    frames = fabricated_trip()
    end_s = frames[-1].t_ms / 1000
    run_trip(sim_trip, tmp_path / "sd", frames, time_ms=UNIX_AT_BOOT)
    run_trip(sim_trip, tmp_path / "flash", frames[:3000], sd=False)
    scenarios = {
        "normal": {},
        "late-network": {"around": [Wifi("cafe", "cafe-password"), Wifi(*HOME, from_s=end_s + 90)]},
        "nas-down": {"nas_down": [(0, end_s + 60)]},
        "nas-down-mid-upload": {"nas_down": [(end_s + 21, end_s + 81)], "rate": 20_000},
        "cut": {"cut": (2, 10_000)},
        "link-lost": {"around": [Wifi(*HOME, to_s=end_s + 23), Wifi(*HOME, from_s=end_s + 60)], "rate": 20_000},
        "sd-fail": {"options": ["--sd-fail", "20"]},
    }
    for name, kwargs in scenarios.items():
        with local_nas(tmp_path / name / "nas") as nas:
            run_net(sim_trip, tmp_path / name / "board", frames, nas, **kwargs)
    # Across boots (test_sim_boot.py): sleep ended by the bus, an update confirmed, one rolled back, a power cut.
    woken = frames + later_trip(WAKE_S)
    boots = {
        "sleep-limit": (woken, None, {"nas_down": [(0, WAKE_S)]}),
        "update": (frames, image("sim-2"), {}),
        "rollback": (woken, image("sim-2"), {"per_boot": lambda n: ["--nas-down", "0:-"] if n == 1 else []}),
        "power-cut": (frames, None, {"per_boot": lambda n: ["--power-cut", "20:5"] if n == 0 else []}),
        "voltage": (frames, None, {"options": ["--battery", f"{end_s + 400:g}:13800"]}),
    }
    for name, (bus, published, kwargs) in boots.items():
        with local_nas(tmp_path / name / "nas") as nas:
            if published is not None:
                publish(nas, published)
            run_net(sim_trip, tmp_path / name / "board", bus, nas, **kwargs)
    # The USB (test_sim_usb.py): the head unit reading the key, the key's queue full, the bridge given and refused.
    with local_nas(tmp_path / "head-unit" / "nas") as nas:
        reads = ["--head-unit", f"0.5:{end_s + 20:g}", "--reads", str(tmp_path / "reads.bin")]
        run_net(sim_trip, tmp_path / "head-unit" / "board", frames, nas, options=reads)
    with local_nas(tmp_path / "stall" / "nas") as nas:
        run_net(sim_trip, tmp_path / "stall" / "board", frames, nas, options=["--stall", "link:10:15"])
    # The battery guard, then the voltage back up (test_sim_boot.py).
    talking = [BusFrame(t, 0x186, bytes(8)) for t in range(1000, 900_000, 50)]
    (tmp_path / "guard" / "out").mkdir(parents=True)
    guard = ["--out", str(tmp_path / "guard" / "out"), "--battery", "60:11000", "--battery", "600:13800"]
    simulate(sim_trip, tmp_path / "guard" / "board", talking, guard)
    bridge_session(sim_trip, tmp_path / "bridge", BRIDGE_VALUE)
    bridge_session(sim_trip, tmp_path / "refused", 0x1234)
    service_session(sim_trip, tmp_path / "service")
    # Polling and the button (test_sim_poll.py, test_sim_stopstart.py): another list from the NAS, faults of the bus.
    slower = definitions(tmp_path, ("period: 0.056", "period: 0.2"))
    asking = ["--poll", "--stop-start", "hears", "--ecu", "18:25:33"]
    for name, faults in {
        "lost": ["--tx-lose", "10:10.5", "--bus-errors", "30:35"],
        "off": ["--tx-refuse", "10:12", "--bus-errors", "30:0"],
    }.items():
        with local_nas(tmp_path / name / "nas", "POLL=1\n", slower) as nas:
            run_net(sim_trip, tmp_path / name / "board", car(SINGLE), nas, options=asking + faults)
    tool = firmware_tool("sim_coverage")
    rows = tool.report(counts, ROOT / "firmware" / "main")
    assert len(rows) == len(list((ROOT / "firmware" / "main").glob("*.c")))
    assert {r.name for r in rows if r.built} == BUILT
    assert tool.share(rows) >= MIN_MAIN_SHARE, tool.share(rows)
