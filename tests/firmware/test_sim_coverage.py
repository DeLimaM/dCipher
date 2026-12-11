"""Share of firmware/main the simulated firmware runs, every file of main/ counted, those it does not build at 0 %.

Runs its own scenarios, with and without network: the share does not depend on which other tests ran. The floor is a
ratchet: raised to the measured share, rounded down, whenever the simulation builds more of main/.
"""

from __future__ import annotations

from simrun import (
    BUILD,
    HOME,
    ROOT,
    UNIX_AT_BOOT,
    Wifi,
    fabricated_trip,
    local_nas,
    run_net,
    run_trip,
    sim_coverage,
)
from test_sim_boot import WAKE_S, image, later_trip, publish

MIN_MAIN_SHARE = 52.0
BUILT = {
    "archive.c",
    "auto_config.c",
    "auto_mode.c",
    "auto_net.c",
    "can_node.c",
    "nas_config.c",
    "ota.c",
    "poll_plan.c",
    "reset_info.c",
    "sleep_mode.c",
    "status_led.c",
    "tailnet.c",
}


def test_share_of_firmware_main_run(sim_trip, tmp_path):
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
    }
    for name, (bus, published, kwargs) in boots.items():
        with local_nas(tmp_path / name / "nas") as nas:
            if published is not None:
                publish(nas, published)
            run_net(sim_trip, tmp_path / name / "board", bus, nas, **kwargs)
    tool = sim_coverage()
    rows = tool.report(BUILD / "main", ROOT / "firmware" / "main")
    assert len(rows) == len(list((ROOT / "firmware" / "main").glob("*.c")))
    assert {r.name for r in rows if r.built} == BUILT
    assert tool.share(rows) >= MIN_MAIN_SHARE
