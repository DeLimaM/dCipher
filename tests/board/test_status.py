"""Board status on the dashboard."""

import json
import math
import re
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path

import pytest
from dashdata import get_json, request, serve_dashboard
from tripdata import NOW

from dcipher import cli
from dcipher.composition import commands
from dcipher.composition.dashboard_app import STATIC_DIR
from dcipher.domain.board import wakes
from dcipher.domain.board.status import BoardStatus, StatusBlock
from dcipher.domain.board.uploads import UploadRun
from dcipher.infrastructure.board.journals import DeviceStatusFile
from dcipher.web.dashboard.board_page import ago, ahead, present_board

RECEIVED = datetime.fromtimestamp(NOW, UTC).isoformat()


def status(**fields):
    return {"received": RECEIVED, **fields}


def present(code, now, upload=None):
    """The page of a status as the board sent it, None for a board that never sent any."""
    received = None if code is None else BoardStatus(StatusBlock(code))
    return present_board(received, upload, now)


def archive(**fields):
    return {"state": "ready", "store": "sd", "sd": "ready", "card_mb": 30436, "unsent": 0, **fields}


def facts(summary):
    return {f["label"]: f for f in summary["facts"]}


# ------------------------------------------------------- status summary ----


def test_the_archive_in_the_internal_flash():
    summary = facts(present(status(heap={"internal_free": 81920, "internal_min": 52000}), NOW))
    assert summary["RAM free"] == {"group": "Board", "label": "RAM free", "value": "80 KiB"}
    assert summary["RAM free, lowest"]["value"] == "50 KiB" and "Allocations refused" not in summary
    refusal = facts(present(status(heap={"internal_free": 40960, "internal_min": 404, "refused": 3}), NOW))
    assert refusal["RAM free, lowest"]["value"] == "0 KiB"
    assert refusal["Allocations refused"]["value"] == "3" and refusal["Allocations refused"]["alert"] is True
    assert "RAM free" not in facts(present(status(), NOW))
    assert "RAM free" not in facts(present(status(heap="x"), NOW))


def test_processor_load():
    cpu = {
        "capture": {"seconds": 300, "load_permille": [123, 31], "peak_permille": [456, 88], "frames_per_s": 1180},
        "link": {"seconds": 60, "load_permille": [400, 50], "peak_permille": [905, 120]},
    }
    load = facts(present(status(cpu=cpu), NOW))
    assert load["CPU capture, mean"] == {"group": "Board", "label": "CPU capture, mean", "value": "12 / 3 %"}
    assert load["CPU capture, peak"]["value"] == "46 / 9 %" and "tip" not in load["CPU capture, peak"]
    # the explanation once, under the last CPU line
    assert load["CPU link, peak"]["tip"] == "CPU: core 0 / core 1; peak: busiest second"
    assert load["CPU link, mean"]["value"] == "40 / 5 %" and load["CPU link, peak"]["value"] == "90 / 12 %"
    alone = facts(present(status(cpu={"link": {"load_permille": [1000, "x"], "peak_permille": [True, 0]}}), NOW))
    assert (
        alone["CPU link, mean"]["value"] == alone["CPU link, peak"]["value"] == "–" and "CPU capture, mean" not in alone
    )
    for without in ({}, "x", None):
        assert not any(k.startswith("CPU") for k in facts(present(status(cpu=without), NOW)))


def test_a_board_never_heard_of():
    assert present(None, NOW) == {
        "state": "never",
        "label": "Board: no contact yet",
        "age": "",
        "facts": [],
    }


def test_everything_is_sent():
    summary = present(
        status(
            archive=archive(),
            archive_uploads_ok=2,
            captures=3,
            frames=120000,
            rssi=-41,
            mode="listen",
            firmware="auto-20-wican",
            defs="2026-11-11.1",
            plan={"etag": "0123456789abcdef", "source": "nas"},
            poll={"requests": 40, "answers": 38, "timeouts": 2},
        ),
        NOW + 720,
    )
    assert (summary["state"], summary["label"], summary["age"]) == ("ok", "Board: all sent", "12 min ago")
    values = {k: f["value"] for k, f in facts(summary).items()}
    assert values["Storage"] == "SD card" and values["Card size"] == "29.7 GB"
    assert values["Waiting for the NAS"] == "0.0 MB" and values["Wi-Fi signal"] == "-41 dBm"
    assert values["Uploads"] == "2" and values["Uploads failed"] == "0"
    assert values["Captures"] == "3" and values["Frames"] == "120,000"
    assert values["Poll list"] == "2026-11-11.1 (NAS)" and values["Poll answers"] == "38 / 40"
    assert values["Poll timeouts"] == "2" and "Polls paused" not in values and "Polls not sent" not in values
    assert values["Version"] == "auto-20-wican" and values["Last error"] == "none"
    assert not any(f.get("alert") for f in summary["facts"])
    # what only happens on a fault: requests that had answered put on pause, requests the CAN driver refused
    faults = facts(present(status(poll={"requests": 40, "answers": 30, "timeouts": 10, "unsent": 4, "pauses": 6}), NOW))
    assert (faults["Polls paused"]["value"], faults["Polls not sent"]["value"]) == ("6", "4")


def test_lines_are_grouped_by_section_in_display_order():
    """Each line names its section; a section's lines follow each other, sections in the order of the details."""
    summary = present(
        status(
            archive=archive(), phase="idle", heap={"internal_free": 1024, "internal_min": 0}, ota={"last": "current"}
        ),
        NOW,
    )
    groups = [f["group"] for f in summary["facts"]]
    assert list(dict.fromkeys(groups)) == ["Link", "Archive", "Bus", "Board", "Firmware"]
    assert groups == sorted(groups, key=["Link", "Archive", "Bus", "Board", "Firmware"].index)


def test_the_fallback_polling_list_is_said():
    summary = present(status(defs="2026-11-11.1", plan={"source": "firmware"}), NOW)
    assert facts(summary)["Poll list"] == {
        "group": "Firmware",
        "label": "Poll list",
        "value": "2026-11-11.1 (firmware)",
    }
    assert facts(present(status(), NOW))["Poll list"]["value"] == "–"


def test_the_settings_of_the_nas():
    def value(config):
        return facts(present(status(config=config), NOW)).get("Settings", {}).get("value")

    assert value({"applied": "", "stored": ""}) == "provisioning only"
    assert value({"applied": "", "stored": "aaaa"}) == "provisioning only, aaaa at next restart"
    assert value({"applied": "aaaa", "stored": "aaaa"}) == "aaaa (NAS)"
    assert value({"applied": "aaaa", "stored": "bbbb"}) == "aaaa (NAS), bbbb at next restart"
    assert value(None) is None  # older firmware: no line


def test_data_waiting_to_be_sent():
    summary = present(status(archive=archive(unsent=2560)), NOW)
    assert summary["state"] == "waiting" and summary["label"] == "Board: 10.0 MB waiting"
    assert facts(summary)["Waiting for the NAS"]["value"] == "10.0 MB"


def test_an_upload_under_way():
    summary = present(
        status(state="uploading", upload_done=256, upload_total=2560, archive=archive(unsent=2304)), NOW + 5
    )
    assert summary["state"] == "uploading" and summary["label"] == "Board: uploading 1.0 of 10.0 MB"
    assert present(status(state="uploading"), NOW)["label"] == "Board: uploading"


@pytest.mark.parametrize(
    ("upload", "text"),
    [
        (UploadRun(NOW - 878, NOW, 24464, 32958, "box"), "95.6 MB in 15 min, 128.7 MB left (box)"),
        (UploadRun(NOW - 30, NOW, 256, 0, ""), "1.0 MB in under 1 min, all sent"),
    ],
)
def test_the_last_upload(upload, text):
    line = facts(present(status(), NOW + 500, upload))["Last upload"]
    assert line == {
        "group": "Archive",
        "label": "Last upload",
        "value": "{at:day}",
        "tip": text,
        "times": {"at": NOW},
    }


def test_the_last_upload_unknown_or_under_way():
    assert "Last upload" not in facts(present(status(), NOW))
    upload = UploadRun(NOW - 60, NOW, 1, 1, "box")
    assert facts(present(status(state="uploading"), NOW + 5, upload))["Last upload"]["value"] == "in progress"


def test_an_interrupted_upload_does_not_stay_shown_as_under_way():
    summary = present(status(state="uploading", upload_done=0, upload_total=2, archive=archive(unsent=2)), NOW + 500)
    assert summary["state"] == "waiting"
    assert present(status(state="uploading", received="not a date"), NOW)["state"] == "ok"


@pytest.mark.parametrize(
    ("fields", "text", "label"),
    [
        ({"archive": archive(write_errors=2)}, "archive write errors", "Write errors"),
        ({"archive": archive(overwritten=2)}, "unsent data overwritten", "Overwritten before upload"),
        ({"archive_lost": 2}, "records lost", "Records lost"),
        ({"bus_off": 2}, "CAN bus-off", "Bus-off events"),
        ({"rx_dropped": 2}, "frames dropped", "Dropped frames"),
    ],
)
def test_alerts(fields, text, label):
    fields.setdefault("archive", archive(unsent=4))
    fields["archive"]["unsent"] = 4
    summary = present(status(**fields), NOW)
    assert summary["state"] == "alert" and summary["label"] == f"Board: {text}"
    assert [f["label"] for f in summary["facts"] if f.get("alert")] == [label]


def test_an_old_error_without_consequence_is_no_alert():
    """The board keeps its last error ("Wi-Fi unreachable") even once the upload succeeds."""
    summary = present(status(last_error="Wi-Fi injoignable"), NOW)
    assert summary["state"] == "ok"
    assert facts(summary)["Last error"]["value"] == "Wi-Fi injoignable"


def test_recording_in_the_internal_flash_is_an_alert():
    summary = facts(present(status(archive=archive(store="flash", sd="absent", card_mb=0)), NOW))
    assert summary["Storage"] == {
        "group": "Archive",
        "label": "Storage",
        "value": "internal flash (SD card absent)",
        "alert": False,
    }
    assert "Card size" not in summary
    without_reader = present(status(archive=archive(store="flash", sd="none")), NOW)
    assert facts(without_reader)["Storage"]["value"] == "internal flash"


def test_an_archive_that_failed_or_is_not_ready_yet():
    failure = present(status(archive=archive(state="failed", store="none", sd="failed", write_errors=3)), NOW)
    assert (failure["state"], failure["label"]) == ("alert", "Board: archive failed")
    assert facts(failure)["Storage"]["value"] == "none (SD card failed), failed" and facts(failure)["Storage"]["alert"]
    boot_time = present(status(archive={"state": "starting", "store": "none", "sd": "idle"}), NOW)
    assert boot_time["state"] == "ok" and facts(boot_time)["Storage"]["value"] == "none (SD card idle), starting"
    unknown = present(status(archive={"store": "tape"}), NOW)
    assert facts(unknown)["Storage"]["value"] == "tape"
    assert "Storage" not in facts(present(status(archive="x"), NOW))


@pytest.mark.parametrize(
    ("fields", "value", "failure"),
    [
        ({"reset": "sleep"}, "wake-up, battery voltage", False),
        ({"reset": "sleep_bus"}, "wake-up, CAN bus", False),
        ({"reset": "sleep_scheduled"}, "wake-up, scheduled", False),
        ({"reset": "poweron"}, "power on", False),
        ({"reset": "settings"}, "restart to apply the NAS settings", False),
        ({"reset": "host_left"}, "restart after the computer left the bridge", False),
        ({"reset": "update"}, "restart on a firmware update", False),
        ({"reset": "brownout"}, "supply voltage drop (brownout)", True),
        ({"reset": "panic", "crash": {"reason": "LoadProhibited"}}, "crash: LoadProhibited", True),
        ({"reset": "task_wdt", "crash": {"reason": ""}}, "crash (task watchdog)", True),
        ({"reset": "sdio", "crash": "x"}, "sdio", False),
    ],
)
def test_the_reason_of_the_last_restart(fields, value, failure):
    done = facts(present(status(**fields), NOW))["Last restart"]
    assert (done["value"], done["alert"]) == (value, failure)


# ------------------------------------------------- next scheduled wake-up ----

SIX_H = 6 * 3600
TRIPSLEEP = Path(__file__).resolve().parents[2] / "firmware/components/tripcore/include/tripsleep.h"


def wake(now=NOW, **fields):
    return facts(present(status(**fields), now)).get("Next wake-up")


def no_contact(now=NOW, **fields):
    return facts(present(status(**fields), now)).get("Wake-ups without contact")


def test_the_sleep_constants_follow_the_firmware():
    text = TRIPSLEEP.read_text(encoding="utf-8")

    def ms(name):
        expr = re.search(rf"#define {name} (.+?)(?:/\*|$)", text, re.M).group(1)
        return math.prod(int(n) for n in re.findall(r"\d+", expr))  # "300000u", "(6u * 3600u * 1000u)"

    assert ms("TS_SCHEDULED_MS") == wakes.SCHEDULED_SECONDS * 1000
    assert ms("TS_SLEEP_DELAY_MS") == wakes.SLEEP_DELAY_SECONDS * 1000
    assert ms("TS_HOLD_MAX_MS") == wakes.HOLD_MAX_SECONDS * 1000
    assert ms("TS_SCHEDULED_MIN_MV") == wakes.SCHEDULED_MIN_MV


def test_the_next_wake_up_after_a_scheduled_one():
    done = wake(phase="scheduled", sleep={"wake_mv": 12600})
    assert done == {
        "group": "Link",
        "label": "Next wake-up",
        "value": "{at} (in 6 h 00 min)",
        "times": {"at": NOW + SIX_H},
    }
    assert wake(NOW + SIX_H - 420, phase="scheduled")["value"] == "{at} (in 7 min)"
    assert no_contact(phase="scheduled") is None


def test_the_next_wake_up_after_a_trip():
    done = wake(NOW + 3600, phase="idle", sleep={"wake_mv": 11900})
    assert done["value"] == "{at} – {until} (in 5 h 00 min)"
    assert done["times"] == {"at": NOW + SIX_H, "until": NOW + SIX_H + 300}


def test_the_next_wake_up_with_data_waiting():
    for phase in ("scheduled", "send_failed"):
        done = wake(phase=phase, archive=archive(unsent=40))
        assert done["times"] == {"at": NOW + SIX_H, "until": NOW + SIX_H + 900}


def test_a_wake_up_expected_without_contact():
    during = wake(NOW + SIX_H + 300, phase="scheduled")
    assert during["value"] == "{at} (due now)" and no_contact(NOW + SIX_H + 300, phase="scheduled") is None
    one = wake(NOW + SIX_H + 601, phase="scheduled")
    assert one["times"] == {"at": NOW + 2 * SIX_H, "until": NOW + 2 * SIX_H + 300}
    assert one["value"] == "{at} – {until} (in 5 h 49 min)"
    assert no_contact(NOW + SIX_H + 601, phase="scheduled") == {
        "group": "Link",
        "label": "Wake-ups without contact",
        "value": "1",
        "tip": "a trip, a known Wi-Fi out of reach, battery below 12.2 V or the battery guard",
    }
    limit = wake(NOW + 2 * SIX_H + 900, phase="idle")  # the second one may still come until + 20 min
    assert limit["times"] == {"at": NOW + 2 * SIX_H, "until": NOW + 2 * SIX_H + 600}
    assert limit["value"] == "{at} – {until} (due now)"
    two = wake(NOW + 2 * SIX_H + 1500, phase="idle")
    assert two["times"] == {"at": NOW + 3 * SIX_H, "until": NOW + 3 * SIX_H + 900}
    assert no_contact(NOW + 2 * SIX_H + 1500, phase="idle")["value"] == "2"


def test_no_wake_up_on_a_low_battery():
    def battery(millivolts):
        return facts(present(status(phase="scheduled", sleep={"wake_mv": millivolts}), NOW)).get("Battery at wake-up")

    assert battery(12300) == {
        "group": "Link",
        "label": "Battery at wake-up",
        "value": "12.3 V",
        "tip": "no scheduled wake-up below 12.2 V",
    }
    assert battery(12400) is None and battery("x") is None


@pytest.mark.parametrize(
    ("phase", "value"),
    [
        ("capture", "6 h after the trip"),
        ("bridge", "none, computer on the USB"),
        ("updating", "after the update restart"),
    ],
)
def test_no_wake_up_to_count(phase, value):
    assert wake(phase=phase) == {"group": "Link", "label": "Next wake-up", "value": value}


def test_no_wake_up_without_a_phase_or_a_date():
    assert wake() is None
    assert wake(phase="") is None
    assert facts(present({"phase": "idle"}, NOW)).get("Next wake-up") is None
    assert facts(present({"phase": "idle", "received": "hier"}, NOW)).get("Next wake-up") is None


def test_a_delay_in_words():
    assert [ahead(s) for s in (-5, 59, 60, 3599, 3600, 7500)] == [
        "due now",
        "due now",
        "in 1 min",
        "in 59 min",
        "in 1 h 00 min",
        "in 2 h 05 min",
    ]


def test_the_call_stack_of_a_crash():
    crash = {"reason": "abort() was called", "backtrace": ["0x42012345", "0x40380001"]}
    summary = facts(present(status(reset="panic", crash=crash), NOW))
    assert summary["Crash backtrace"]["value"] == "0x42012345 0x40380001"
    assert "Crash backtrace" not in facts(present(status(reset="panic", crash={"backtrace": []}), NOW))
    without = facts(present(status(reset=3), NOW))
    assert without["Last restart"]["value"] == "–" and "Crash backtrace" not in without


@pytest.mark.parametrize(
    ("ota", "value", "alert"),
    [
        ({"pending": False, "rejected": "", "last": "current"}, "current", False),
        ({"pending": True, "rejected": "", "last": "not checked"}, "not checked, this image not confirmed yet", False),
        (
            {"pending": False, "rejected": "auto-28-wican", "last": "rejected"},
            "rejected, auto-28-wican rolled back",
            True,
        ),
        (
            {"pending": False, "offered": True, "rejected": "", "last": "install"},
            "install, new image waiting, sleep held",
            False,
        ),
        ({"rejected": 3, "offered": "yes"}, "–", False),
    ],
)
def test_the_firmware_update(ota, value, alert):
    done = facts(present(status(ota=ota), NOW))["Update"]
    assert (done["value"], done["alert"]) == (value, alert)


def test_a_firmware_without_remote_update():
    assert "Update" not in facts(present(status(), NOW))


def test_missing_or_wrong_fields():
    summary = present({"archive": {"unsent": "x"}, "rssi": "y", "captures": True, "received": 12}, NOW)
    assert summary["state"] == "ok" and summary["age"] == "unknown"
    assert facts(summary)["Wi-Fi signal"]["value"] == "–" and facts(summary)["Captures"]["value"] == "0"


@pytest.mark.parametrize(
    ("secondes", "text"),
    [
        (None, "unknown"),
        (5, "just now"),
        (60, "1 min ago"),
        (3599, "59 min ago"),
        (7200, "2 h ago"),
        (172800, "2 d ago"),
    ],
)
def test_the_age_of_the_last_contact(secondes, text):
    assert ago(secondes) == text


def test_a_date_in_the_future():
    assert present(status(), NOW - 100)["age"] == "just now"


@pytest.mark.parametrize("content", ["not json", "[1, 2]"])
def test_an_unreadable_file(tmp_path, content):
    path = tmp_path / "device.json"
    path.write_text(content)
    assert DeviceStatusFile(path).read() is None


def test_a_missing_file(tmp_path):
    assert DeviceStatusFile(tmp_path / "absent").read() is None


# ------------------------------------------------------- dashboard ----


@pytest.fixture
def run(tmp_path, defs):
    with ExitStack() as stack:
        yield lambda code: stack.enter_context(serve_dashboard(tmp_path, defs, board_status=code))


def test_the_route_exists_only_if_configured(run, tmp_path):
    assert request(run(None), "/api/board")[0].status == 404
    path = tmp_path / "device.json"
    server = run(path)
    assert get_json(server, "/api/board")["state"] == "never"
    path.write_text(json.dumps({"received": datetime.now(UTC).isoformat(), "archive": {"unsent": 2}}))
    summary = get_json(server, "/api/board")
    assert summary["state"] == "waiting" and summary["age"] == "just now"
    assert "Last upload" not in facts(summary)
    line = {"received": RECEIVED, "boot": 1, "state": "uploading", "upload_done": 0, "unsent": 256}
    (tmp_path / "heap.jsonl").write_text(json.dumps(line) + "\n")
    summary = get_json(server, "/api/board")
    assert facts(summary)["Last upload"]["tip"] == "0.0 MB in under 1 min, 1.0 MB left"


def test_the_page_loads_the_board_script(run):
    server = run(None)
    assert '<script src="/board.js"></script>' in request(server, "/")[1].decode()
    answer, body = request(server, "/board.js")
    assert answer.status == 200 and body == (STATIC_DIR / "board.js").read_bytes()
    assert b"innerHTML" not in body  # the content comes from the network


def test_the_option_of_the_command(monkeypatch, tmp_path):
    seen_one = {}

    class FakeServer:
        server_address = ("127.0.0.1", 8765)

        def serve_forever(self):
            raise KeyboardInterrupt

        def server_close(self):
            pass

    def factory(address, access, sessions, defs, board_status):
        seen_one.update(board_status=board_status)
        return FakeServer()

    monkeypatch.setattr(commands, "dashboard_server", factory)
    assert cli.main(["dash", "--out", str(tmp_path), "--board-status", str(tmp_path / "d.json")]) == 0
    assert seen_one["board_status"] == tmp_path / "d.json"


def test_the_module_documents_the_fields_of_the_upload():
    assert "upload_total" in BoardStatus.__doc__ and "unsent" in BoardStatus.__doc__


def test_an_unknown_state_does_not_change_the_summary():
    assert present(status(state="live"), NOW + 5)["state"] == "ok"


def test_phase_of_the_state_machine_shown_when_sent():
    phase = facts(present(status(phase="scheduled"), NOW))["Phase"]
    assert phase == {"group": "Bus", "label": "Phase", "value": "scheduled"}
    assert "Phase" not in facts(present(status(), NOW))  # a status without phase
    assert "Phase" not in facts(present(status(phase=3), NOW))
