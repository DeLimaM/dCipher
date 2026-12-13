"""Board status for the dashboard: summary computed here, the interface only displays it.

Source: `device.json`, written by `ingest` on each `POST /api/device`. The board only sends the whole bus, kept in its
archive (microSD, or internal memory without a card): the archive status is in `archive`, `unsent` in sectors.
During an upload, it adds `state` set to "uploading" (archive behind), `upload_done` and `upload_total` in sectors;
during a capture followed live, `state` set to "live". `plan` says where the poll list comes from; `config`, which NAS
settings (`/api/config`) are `applied` at this boot and which are `stored` for the next one (etags, never the values).
`reset` says why the current boot happened, `crash` the cause and call stack of the crash that caused it.
`heap` gives the internal RAM free now and its lowest point since boot, in bytes (`internal_free`, `internal_min`),
and the allocations refused since boot (`refused`, docs/protocols.md). `cpu` gives the load of each core since boot,
by phase (`capture`, `link`), mean and busiest second, in thousandths.
The next scheduled wake-up is worked out here: the board only counts a fixed delay from the moment it falls asleep, and
it drops the Wi-Fi before that, so it cannot send the date itself.
The content comes from the network: any field can be missing or wrong.
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any

UPLOAD_STALE_SECONDS = 120.0  # cut during an upload: the board could not say it was finished
MINUTE, HOUR, DAY = 60, 3600, 86400
SECTOR_KIB = 4  # archive sector (tcarchive.h, core/archive.py)
NEVER, UPLOADING, LIVE, ALERT, WAITING, OK = "never", "uploading", "live", "alert", "waiting", "ok"
# Sleep of the board (firmware/components/tripcore/include/tripsleep.h, checked by the tests).
SCHEDULED_SECONDS = 6 * HOUR  # TS_SCHEDULED_MS: asleep that long, the board wakes on its own
SLEEP_DELAY_SECONDS = 5 * MINUTE  # TS_SLEEP_DELAY_MS: bus silent that long, the board falls asleep
HOLD_MAX_SECONDS = 10 * MINUTE  # TS_HOLD_MAX_MS: sleep held that much longer at most while data waits for the NAS
SCHEDULED_MIN_MV = 12200  # TS_SCHEDULED_MIN_MV: no scheduled wake-up below it
LOW_BATTERY_MV = SCHEDULED_MIN_MV + 200  # last voltage read this close: the wake-up may not come
# A scheduled wake-up reports within seconds; one that does not within this delay is counted as unseen.
UNSEEN_AFTER_SECONDS = 10 * MINUTE
WAKE_LABEL = "Next scheduled wake-up"
# Phases with no sleep ahead to count from.
NO_WAKE = {
    "capture": "6 h after the bus falls silent for 5 min",
    "bridge": "none while a computer is on the USB",
    "updating": "after the restart on the update",
}
STORES = {"sd": "SD card", "flash": "internal flash", "none": "none"}
# By severity: the first one present gives the alert its name. (block, field): block None for the root.
ALERTS = (
    (("archive", "write_errors"), "archive write errors", "Archive write errors"),
    (("archive", "overwritten"), "unsent data overwritten", "Sectors overwritten unsent"),
    ((None, "archive_lost"), "records lost", "Records lost"),
    ((None, "bus_off"), "CAN bus-off", "Bus-off events"),
    ((None, "rx_dropped"), "frames dropped", "Dropped frames"),
)

# Reason for the current boot (`reset`: esp_reset_reason name, "sleep" on wake-up by the battery voltage, "sleep_bus"
# on wake-up by CAN bus activity, "sleep_scheduled" on the wake-up every 6 h asleep, "settings" for the restart that
# applies the NAS settings, "host_left" for the restart out of the bridge once the computer is gone): label, fault
# or not.
RESETS = {
    "sleep": ("woke from sleep (battery voltage)", False),
    "sleep_bus": ("woke from sleep (CAN bus activity)", False),
    "sleep_scheduled": ("woke from sleep (scheduled, every 6 h)", False),
    "poweron": ("power on", False),
    "sw": ("software restart", False),
    "settings": ("restart to apply the NAS settings", False),
    "host_left": ("restart after the computer left the bridge", False),
    "update": ("restart on a firmware update", False),
    "brownout": ("supply voltage drop (brownout)", True),
    "pwr_glitch": ("power glitch", True),
    "panic": ("crash", True),
    "int_wdt": ("crash (interrupt watchdog)", True),
    "task_wdt": ("crash (task watchdog)", True),
    "wdt": ("crash (watchdog)", True),
    "cpu_lockup": ("crash (CPU lockup)", True),
}


def read_status(path: Path) -> dict[str, Any] | None:
    """Last status sent by the board, None if missing or unreadable."""
    try:
        status = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return status if isinstance(status, dict) else None


def _block(status: dict[str, Any], key: str | None) -> dict[str, Any]:
    if key is None:
        return status
    value = status.get(key)
    return value if isinstance(value, dict) else {}


def _count(status: dict[str, Any], key: str) -> int:
    value = status.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _mb(sectors: int) -> str:
    return f"{sectors * SECTOR_KIB / 1024:.1f}"


def _age_seconds(status: dict[str, Any], now: float) -> float | None:
    try:
        return max(0.0, now - datetime.fromisoformat(status["received"]).timestamp())
    except (KeyError, TypeError, ValueError):
        return None


def age_text(seconds: float | None) -> str:
    """Age in words: just now, minutes, hours, days."""
    if seconds is None:
        return "unknown"
    if seconds < MINUTE:
        return "just now"
    if seconds < HOUR:
        return f"{int(seconds // MINUTE)} min ago"
    if seconds < DAY:
        return f"{int(seconds // HOUR)} h ago"
    return f"{int(seconds // DAY)} d ago"


def in_text(seconds: float) -> str:
    """Delay ahead in words: "in 2 h 05 min", "in 7 min", "due now"."""
    minutes = int(seconds // MINUTE)
    if minutes < 1:
        return "due now"
    if minutes < 60:
        return f"in {minutes} min"
    return f"in {minutes // 60} h {minutes % 60:02d} min"


def _wake_fact(status: dict[str, Any], now: float) -> dict[str, Any] | None:
    """Next scheduled wake-up, from the last status: `times` holds the instants (Unix seconds) that the interface puts
    in `value` at `{at}` and `{until}`, in local time. None for a firmware that does not send its phase."""
    phase = status.get("phase")
    if not isinstance(phase, str) or not phase:
        return None
    if phase in NO_WAKE:
        return {"label": WAKE_LABEL, "value": NO_WAKE[phase]}
    try:
        received = datetime.fromisoformat(status["received"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return None
    # On a scheduled wake-up with nothing left to send, the board falls asleep right after its status. Otherwise the
    # bus fell silent before the status (a capture stops any connection), so sleep comes at most SLEEP_DELAY_SECONDS
    # after it, HOLD_MAX_SECONDS more while data waits for the NAS.
    if _count(_block(status, "archive"), "unsent"):
        spread = SLEEP_DELAY_SECONDS + HOLD_MAX_SECONDS
    else:
        spread = 0 if phase == "scheduled" else SLEEP_DELAY_SECONDS
    # Wake-up k (from 0) falls between first + k periods and SLEEP_DELAY_SECONDS more per wake-up before it: one that
    # could not reach the NAS stays awake up to that long (Wi-Fi scan). Unseen once UNSEEN_AFTER_SECONDS past its end.
    first = received + SCHEDULED_SECONDS
    late = now - first - spread - UNSEEN_AFTER_SECONDS
    unseen = max(0, math.ceil(late / (SCHEDULED_SECONDS + SLEEP_DELAY_SECONDS)))
    at = first + unseen * SCHEDULED_SECONDS
    until = at + spread + unseen * SLEEP_DELAY_SECONDS
    when = "around {at}" if until == at else "between {at} and {until}"
    value = f"{when} ({in_text(at - now)}), then every 6 h"
    if unseen:
        value += (
            f"; {unseen} expected wake-up{'s' if unseen > 1 else ''} without contact "
            f"(a trip, a known Wi-Fi out of reach, battery below {SCHEDULED_MIN_MV / 1000:.1f} V or the battery guard)"
        )
    mv = _block(status, "sleep").get("wake_mv")
    if phase == "scheduled" and type(mv) is int and mv < LOW_BATTERY_MV:
        value += f"; battery at {mv / 1000:.1f} V, none below {SCHEDULED_MIN_MV / 1000:.1f} V"
    times = {"at": at} if until == at else {"at": at, "until": until}
    return {"label": WAKE_LABEL, "value": value, "times": times}


def _archive_failed(archive: dict[str, Any]) -> bool:
    """Nothing is kept: neither microSD nor usable internal memory."""
    return archive.get("state") == "failed"


def _state(status: dict[str, Any], age: float | None) -> tuple[str, str]:
    fresh = age is not None and age < UPLOAD_STALE_SECONDS
    if status.get("state") == "uploading" and fresh:
        done, total = _count(status, "upload_done"), _count(status, "upload_total")
        return UPLOADING, f"Board: uploading {_mb(done)} of {_mb(total)} MB" if total else "Board: uploading"
    if status.get("state") == "live" and fresh:
        return LIVE, "Board: streaming"
    archive = _block(status, "archive")
    if _archive_failed(archive):
        return ALERT, "Board: archive failed"
    for (block, key), short, _ in ALERTS:
        if _count(_block(status, block), key):
            return ALERT, f"Board: {short}"
    unsent = _count(archive, "unsent")
    if unsent:
        return WAITING, f"Board: {_mb(unsent)} MB waiting"
    return OK, "Board: all sent"


def _store_fact(archive: dict[str, Any]) -> dict[str, Any]:
    store = str(archive.get("store", "–"))
    value = STORES.get(store, store)
    size = _count(archive, "card_mb")
    if store == "sd" and size:
        value += f", {size / 1024:.1f} GB"
    sd = archive.get("sd")
    if store != "sd" and sd not in (None, "none"):  # fallback to internal memory: say why
        value += f" (SD card {sd})"
    if archive.get("state") not in (None, "ready"):
        value += f", {archive['state']}"
    return {"label": "Archive", "value": value, "alert": _archive_failed(archive)}


def _plan_fact(status: dict[str, Any]) -> dict[str, Any]:
    plan = _block(status, "plan")
    source = plan.get("source")
    value = str(status.get("defs", "–"))
    if source:
        value += f" (from {'the NAS' if source == 'nas' else 'the firmware'})"
    return {"label": "Poll list", "value": value}


def _config_fact(status: dict[str, Any]) -> dict[str, Any] | None:
    config = _block(status, "config")
    if not config:
        return None  # firmware without NAS settings
    applied, stored = config.get("applied"), config.get("stored")
    value = f"from the NAS ({applied})" if applied else "provisioning only"
    if stored and stored != applied:
        value += f", {stored} at next restart"
    return {"label": "Board settings", "value": value}


def _reset_facts(status: dict[str, Any]) -> list[dict[str, Any]]:
    reset = status.get("reset")
    if not isinstance(reset, str):
        return [{"label": "Last restart", "value": "–"}]
    text, fault = RESETS.get(reset, (reset, False))
    crash = _block(status, "crash")
    reason = crash.get("reason")
    if isinstance(reason, str) and reason:
        text += f": {reason}"
    facts = [{"label": "Last restart", "value": text, "alert": fault}]
    backtrace = crash.get("backtrace")
    if isinstance(backtrace, list) and backtrace:
        facts.append({"label": "Crash backtrace", "value": " ".join(str(pc) for pc in backtrace)})
    return facts


def _heap_fact(status: dict[str, Any]) -> dict[str, Any] | None:
    """Internal RAM of the board: free now, lowest since boot, refused allocations (an alert). None for a firmware that
    does not send it."""
    heap = _block(status, "heap")
    if "internal_free" not in heap:
        return None
    value = f"{_count(heap, 'internal_free') // 1024} KiB, {_count(heap, 'internal_min') // 1024} KiB at least"
    refused = _count(heap, "refused")
    if refused:
        value += f", {refused} allocation{'s' if refused > 1 else ''} refused"
    return {"label": "Internal RAM free", "value": value, "alert": refused > 0}


def _percent_pair(value: Any) -> str:
    """`[core 0, core 1]` in thousandths → "12 / 3 %"."""
    if not (isinstance(value, list) and len(value) == 2 and all(type(v) is int for v in value)):
        return "–"
    return f"{value[0] / 10:.0f} / {value[1] / 10:.0f} %"


def _cpu_fact(status: dict[str, Any]) -> dict[str, Any] | None:
    """CPU load of each core since boot, by phase: mean and busiest second. None for a firmware that does not send
    it."""
    cpu = status.get("cpu")
    if not isinstance(cpu, dict):
        return None
    parts = []
    for phase in ("capture", "link"):
        block = _block(cpu, phase)
        if block:
            parts.append(
                f"{phase} {_percent_pair(block.get('load_permille'))} mean, "
                f"{_percent_pair(block.get('peak_permille'))} busiest second"
            )
    return {"label": "CPU load, core 0 / 1", "value": "; ".join(parts) or "–"}


def _update_fact(status: dict[str, Any]) -> dict[str, Any] | None:
    """Firmware update over the air (firmware/main/ota.c): a rolled-back image is an alert."""
    ota = _block(status, "ota")
    if not ota:
        return None  # firmware without updates over the air
    parts = [str(ota.get("last") or "–")]
    if ota.get("pending") is True:
        parts.append("this image not confirmed yet")
    if ota.get("offered") is True:
        parts.append("new image waiting, sleep held")
    rejected = ota.get("rejected")
    rolled_back = isinstance(rejected, str) and bool(rejected)
    if rolled_back:
        parts.append(f"{rejected} rolled back")
    return {"label": "Firmware update", "value": ", ".join(parts), "alert": rolled_back}


def _poll_fact(poll: dict[str, Any]) -> dict[str, Any]:
    """Polling since the board started: answers, silences, and what only happens on a fault (requests that had
    answered put on pause, requests the CAN driver refused)."""
    parts = [f"{_count(poll, 'answers')} of {_count(poll, 'requests')}", f"{_count(poll, 'timeouts')} timeouts"]
    parts += [
        f"{count} {label}"
        for key, label in (("pauses", "paused"), ("unsent", "not sent"))
        if (count := _count(poll, key))
    ]
    return {"label": "Poll answers", "value": ", ".join(parts)}


def _facts(status: dict[str, Any], age: float | None, now: float) -> list[dict[str, Any]]:
    archive = _block(status, "archive")
    poll = _block(status, "poll")
    facts: list[dict[str, Any]] = [{"label": "Last contact", "value": age_text(age)}]
    if fact := _wake_fact(status, now):
        facts.append(fact)
    if archive:
        facts.append(_store_fact(archive))
    facts += [
        {"label": "Waiting for the NAS", "value": f"{_mb(_count(archive, 'unsent'))} MB"},
        {
            "label": "Uploads since start",
            "value": f"{_count(status, 'archive_uploads_ok')} ok, {_count(status, 'archive_uploads_failed')} failed",
        },
        {"label": "Captures since start", "value": str(_count(status, "captures"))},
        {"label": "Frames received", "value": str(_count(status, "frames"))},
        {"label": "Wi-Fi signal", "value": f"{status['rssi']} dBm" if _count(status, "rssi") else "–"},
        *([fact] if (fact := _heap_fact(status)) else []),
        *([fact] if (fact := _cpu_fact(status)) else []),
        {"label": "Mode", "value": str(status.get("mode", "–"))},
        *([{"label": "Phase", "value": phase}] if isinstance(phase := status.get("phase"), str) and phase else []),
        _plan_fact(status),
        *([fact] if (fact := _config_fact(status)) else []),
        _poll_fact(poll),
    ]
    for (block, key), _, label in ALERTS:
        count = _count(_block(status, block), key)
        facts.append({"label": label, "value": str(count), "alert": count > 0})
    facts.append({"label": "Last error", "value": str(status.get("last_error") or "none")})
    facts += _reset_facts(status)
    facts.append({"label": "Firmware", "value": str(status.get("firmware", "–"))})
    if fact := _update_fact(status):
        facts.append(fact)
    return facts


def summarize(status: dict[str, Any] | None, now: float) -> dict[str, Any]:
    """The board's state, label and facts for the dashboard."""
    if status is None:
        return {"state": NEVER, "label": "Board: no contact yet", "age": "", "facts": []}
    age = _age_seconds(status, now)
    state, label = _state(status, age)
    return {"state": state, "label": label, "age": age_text(age), "facts": _facts(status, age, now)}
