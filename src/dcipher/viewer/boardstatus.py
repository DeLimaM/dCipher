"""Board status for the dashboard: summary computed here, the interface only displays it.

Source: `device.json`, written by `ingest` on each `POST /api/device`. The board only sends the whole bus, kept in its
archive (microSD, or internal memory without a card): the archive status is in `archive`, `unsent` in sectors.
During an upload, it adds `state` set to "uploading" (archive behind), `upload_done` and `upload_total` in sectors.
`plan` says where the poll list comes from; `config`, which NAS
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
NEVER, UPLOADING, ALERT, WAITING, OK = "never", "uploading", "alert", "waiting", "ok"
# Sleep of the board (firmware/components/tripcore/include/tripsleep.h, checked by the tests).
SCHEDULED_SECONDS = 6 * HOUR  # TS_SCHEDULED_MS: asleep that long, the board wakes on its own
SLEEP_DELAY_SECONDS = 5 * MINUTE  # TS_SLEEP_DELAY_MS: bus silent that long, the board falls asleep
HOLD_MAX_SECONDS = 10 * MINUTE  # TS_HOLD_MAX_MS: sleep held that much longer at most while data waits for the NAS
SCHEDULED_MIN_MV = 12200  # TS_SCHEDULED_MIN_MV: no scheduled wake-up below it
LOW_BATTERY_MV = SCHEDULED_MIN_MV + 200  # last voltage read this close: the wake-up may not come
# A scheduled wake-up reports within seconds; one that does not within this delay is counted as unseen.
UNSEEN_AFTER_SECONDS = 10 * MINUTE
WAKE_LABEL = "Next wake-up"
# Phases with no sleep ahead to count from.
NO_WAKE = {
    "capture": "6 h after the trip",
    "bridge": "none, computer on the USB",
    "updating": "after the update restart",
}
STORES = {"sd": "SD card", "flash": "internal flash", "none": "none"}
# Sections of the details, in display order.
LINK, ARCHIVE, BUS, BOARD, FIRMWARE = "Link", "Archive", "Bus", "Board", "Firmware"
# By severity: the first one present gives the alert its name. (block, field): block None for the root.
ALERTS = (
    (("archive", "write_errors"), "archive write errors", ARCHIVE, "Write errors"),
    (("archive", "overwritten"), "unsent data overwritten", ARCHIVE, "Overwritten before upload"),
    ((None, "archive_lost"), "records lost", ARCHIVE, "Records lost"),
    ((None, "bus_off"), "CAN bus-off", BUS, "Bus-off events"),
    ((None, "rx_dropped"), "frames dropped", BUS, "Dropped frames"),
)

# Reason for the current boot (`reset`: esp_reset_reason name, "sleep" on wake-up by the battery voltage, "sleep_bus"
# on wake-up by CAN bus activity, "sleep_scheduled" on the wake-up every 6 h asleep, "settings" for the restart that
# applies the NAS settings, "host_left" for the restart out of the bridge once the computer is gone): label, fault
# or not.
RESETS = {
    "sleep": ("wake-up, battery voltage", False),
    "sleep_bus": ("wake-up, CAN bus", False),
    "sleep_scheduled": ("wake-up, scheduled", False),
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


def _fact(group: str, label: str, value: str, **extra: Any) -> dict[str, Any]:
    """One line of the details: its section, its name, its value (a number with its unit when it is one)."""
    return {"group": group, "label": label, "value": value, **extra}


def _number(value: int) -> str:
    return f"{value:,}"


def _wake_facts(status: dict[str, Any], now: float) -> list[dict[str, Any]]:
    """Next scheduled wake-up, from the last status: `times` holds the instants (Unix seconds) that the interface puts
    in `value` at `{at}` and `{until}`, in local time. Nothing for a firmware that does not send its phase."""
    phase = status.get("phase")
    if not isinstance(phase, str) or not phase:
        return []
    if phase in NO_WAKE:
        return [_fact(LINK, WAKE_LABEL, NO_WAKE[phase])]
    try:
        received = datetime.fromisoformat(status["received"]).timestamp()
    except (KeyError, TypeError, ValueError):
        return []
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
    when = "{at}" if until == at else "{at} – {until}"
    times = {"at": at} if until == at else {"at": at, "until": until}
    facts = [_fact(LINK, WAKE_LABEL, f"{when} ({in_text(at - now)})", times=times, tip="then every 6 h")]
    if unseen:
        why = f"a trip, a known Wi-Fi out of reach, battery below {SCHEDULED_MIN_MV / 1000:.1f} V or the battery guard"
        facts.append(_fact(LINK, "Wake-ups without contact", str(unseen), tip=why))
    mv = _block(status, "sleep").get("wake_mv")
    if phase == "scheduled" and type(mv) is int and mv < LOW_BATTERY_MV:
        tip = f"no scheduled wake-up below {SCHEDULED_MIN_MV / 1000:.1f} V"
        facts.append(_fact(LINK, "Battery at wake-up", f"{mv / 1000:.1f} V", tip=tip))
    return facts


def _archive_failed(archive: dict[str, Any]) -> bool:
    """Nothing is kept: neither microSD nor usable internal memory."""
    return archive.get("state") == "failed"


def _state(status: dict[str, Any], age: float | None) -> tuple[str, str]:
    fresh = age is not None and age < UPLOAD_STALE_SECONDS
    if status.get("state") == "uploading" and fresh:
        done, total = _count(status, "upload_done"), _count(status, "upload_total")
        return UPLOADING, f"Board: uploading {_mb(done)} of {_mb(total)} MB" if total else "Board: uploading"
    archive = _block(status, "archive")
    if _archive_failed(archive):
        return ALERT, "Board: archive failed"
    for (block, key), short, _, _ in ALERTS:
        if _count(_block(status, block), key):
            return ALERT, f"Board: {short}"
    unsent = _count(archive, "unsent")
    if unsent:
        return WAITING, f"Board: {_mb(unsent)} MB waiting"
    return OK, "Board: all sent"


def _store_facts(archive: dict[str, Any]) -> list[dict[str, Any]]:
    store = str(archive.get("store", "–"))
    value = STORES.get(store, store)
    sd = archive.get("sd")
    if store != "sd" and sd not in (None, "none"):  # fallback to internal memory: say why
        value += f" (SD card {sd})"
    if archive.get("state") not in (None, "ready"):
        value += f", {archive['state']}"
    facts = [_fact(ARCHIVE, "Storage", value, alert=_archive_failed(archive))]
    size = _count(archive, "card_mb")
    if store == "sd" and size:
        facts.append(_fact(ARCHIVE, "Card size", f"{size / 1024:.1f} GB"))
    return facts


def _source(source: Any) -> str:
    if not source:
        return ""
    return " (NAS)" if source == "nas" else " (firmware)"


def _config_fact(status: dict[str, Any]) -> dict[str, Any] | None:
    config = _block(status, "config")
    if not config:
        return None  # firmware without NAS settings
    applied, stored = config.get("applied"), config.get("stored")
    value = f"{applied} (NAS)" if applied else "provisioning only"
    if stored and stored != applied:
        value += f", {stored} at next restart"
    return _fact(FIRMWARE, "Settings", value)


def _reset_facts(status: dict[str, Any]) -> list[dict[str, Any]]:
    reset = status.get("reset")
    if not isinstance(reset, str):
        return [_fact(BOARD, "Last restart", "–")]
    text, fault = RESETS.get(reset, (reset, False))
    crash = _block(status, "crash")
    reason = crash.get("reason")
    if isinstance(reason, str) and reason:
        text += f": {reason}"
    facts = [_fact(BOARD, "Last restart", text, alert=fault)]
    backtrace = crash.get("backtrace")
    if isinstance(backtrace, list) and backtrace:
        facts.append(_fact(BOARD, "Crash backtrace", " ".join(str(pc) for pc in backtrace)))
    return facts


def _heap_facts(status: dict[str, Any]) -> list[dict[str, Any]]:
    """Internal RAM of the board: free now, lowest since boot, refused allocations (an alert). Nothing for a firmware
    that does not send it."""
    heap = _block(status, "heap")
    if "internal_free" not in heap:
        return []
    facts = [
        _fact(BOARD, "RAM free", f"{_count(heap, 'internal_free') // 1024} KiB"),
        _fact(BOARD, "RAM free, lowest", f"{_count(heap, 'internal_min') // 1024} KiB"),
    ]
    if refused := _count(heap, "refused"):
        facts.append(_fact(BOARD, "Allocations refused", str(refused), alert=True))
    return facts


def _percent_pair(value: Any) -> str:
    """`[core 0, core 1]` in thousandths → "12 / 3 %"."""
    if not (isinstance(value, list) and len(value) == 2 and all(type(v) is int for v in value)):
        return "–"
    return f"{value[0] / 10:.0f} / {value[1] / 10:.0f} %"


def _cpu_facts(status: dict[str, Any]) -> list[dict[str, Any]]:
    """CPU load of each core since boot, by phase: mean and busiest second. Nothing for a firmware that does not
    send it."""
    cpu = status.get("cpu")
    if not isinstance(cpu, dict):
        return []
    facts = []
    for phase in ("capture", "link"):
        if block := _block(cpu, phase):
            facts += [
                _fact(BOARD, f"CPU {phase}, mean", _percent_pair(block.get("load_permille")), tip="core 0 / core 1"),
                _fact(
                    BOARD,
                    f"CPU {phase}, peak",
                    _percent_pair(block.get("peak_permille")),
                    tip="busiest second, core 0 / core 1",
                ),
            ]
    return facts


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
    return _fact(FIRMWARE, "Update", ", ".join(parts), alert=rolled_back)


def _poll_facts(poll: dict[str, Any]) -> list[dict[str, Any]]:
    """Polling since the board started: answers, silences, and what only happens on a fault (requests that had
    answered put on pause, requests the CAN driver refused)."""
    facts = [
        _fact(BUS, "Poll answers", f"{_number(_count(poll, 'answers'))} / {_number(_count(poll, 'requests'))}"),
        _fact(BUS, "Poll timeouts", _number(_count(poll, "timeouts"))),
    ]
    for key, label in (("pauses", "Polls paused"), ("unsent", "Polls not sent")):
        if count := _count(poll, key):
            facts.append(_fact(BUS, label, _number(count)))
    return facts


def _alert_facts(status: dict[str, Any], group: str) -> list[dict[str, Any]]:
    facts = []
    for (block, key), _, section, label in ALERTS:
        if section == group:
            count = _count(_block(status, block), key)
            facts.append(_fact(group, label, _number(count), alert=count > 0))
    return facts


def _facts(status: dict[str, Any], age: float | None, now: float) -> list[dict[str, Any]]:
    archive = _block(status, "archive")
    phase = status.get("phase")
    rssi = status.get("rssi")
    plan_source = _block(status, "plan").get("source")
    return [
        _fact(LINK, "Last contact", age_text(age)),
        *_wake_facts(status, now),
        _fact(LINK, "Wi-Fi signal", f"{rssi} dBm" if _count(status, "rssi") else "–"),
        _fact(LINK, "Uploads", _number(_count(status, "archive_uploads_ok"))),
        _fact(LINK, "Uploads failed", _number(_count(status, "archive_uploads_failed"))),
        *(_store_facts(archive) if archive else []),
        _fact(ARCHIVE, "Waiting for the NAS", f"{_mb(_count(archive, 'unsent'))} MB"),
        *_alert_facts(status, ARCHIVE),
        _fact(BUS, "Mode", str(status.get("mode", "–"))),
        *([_fact(BUS, "Phase", phase)] if isinstance(phase, str) and phase else []),
        _fact(BUS, "Captures", _number(_count(status, "captures"))),
        _fact(BUS, "Frames", _number(_count(status, "frames"))),
        *_alert_facts(status, BUS),
        *_poll_facts(_block(status, "poll")),
        *_heap_facts(status),
        *_cpu_facts(status),
        *_reset_facts(status),
        _fact(BOARD, "Last error", str(status.get("last_error") or "none")),
        _fact(FIRMWARE, "Version", str(status.get("firmware", "–"))),
        *([fact] if (fact := _update_fact(status)) else []),
        _fact(FIRMWARE, "Poll list", f"{status.get('defs', '–')}{_source(plan_source)}"),
        *([fact] if (fact := _config_fact(status)) else []),
    ]


def summarize(status: dict[str, Any] | None, now: float) -> dict[str, Any]:
    """The board's state, label and facts for the dashboard."""
    if status is None:
        return {"state": NEVER, "label": "Board: no contact yet", "age": "", "facts": []}
    age = _age_seconds(status, now)
    state, label = _state(status, age)
    return {"state": state, "label": label, "age": age_text(age), "facts": _facts(status, age, now)}
