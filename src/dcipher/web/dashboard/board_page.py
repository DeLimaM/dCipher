"""The board's details: what the browser shows about its last status."""

from __future__ import annotations

import dataclasses
import time
from dataclasses import dataclass
from typing import Any

from ...application.board import BoardStatusRepository, UploadHistory
from ...domain.board.status import BoardAlert, BoardState, BoardStatus, StatusBlock
from ...domain.board.uploads import UploadRun
from ...domain.board.wakes import SCHEDULED_MIN_MV, NextWakeUp
from ..http.messages import Request, Response

MINUTE = 60
HOUR = 3600
DAY = 86400


def ago(seconds: float | None) -> str:
    """A delay behind: "just now", "7 min ago", "2 h ago", "3 d ago"; "unknown" for None."""
    if seconds is None:
        return "unknown"
    if seconds < MINUTE:
        return "just now"
    if seconds < HOUR:
        return f"{int(seconds // MINUTE)} min ago"
    if seconds < DAY:
        return f"{int(seconds // HOUR)} h ago"
    return f"{int(seconds // DAY)} d ago"


def lasting(seconds: float) -> str:
    """A duration to the nearest minute: "under 1 min", "15 min"."""
    return "under 1 min" if seconds < MINUTE else f"{round(seconds / MINUTE)} min"


def ahead(seconds: float) -> str:
    """A delay to come: "in 2 h 05 min", "in 7 min", "due now"."""
    minutes = int(seconds // MINUTE)
    if minutes < 1:
        return "due now"
    if minutes < 60:
        return f"in {minutes} min"
    return f"in {minutes // 60} h {minutes % 60:02d} min"


@dataclass(frozen=True)
class Fact:
    """One line of the board's details: a name and its value, filed under a section."""

    section: str
    label: str
    value: str
    alert: bool | None = None  # shown as a fault; None where the line can never be one
    tip: str | None = None  # explanation shown under the value
    times: dict[str, float] | None = None  # Unix seconds, shown in `value` in local time: `{name}`, `{name:day}`

    def to_json(self) -> dict[str, Any]:
        """The line as the browser receives it, unused fields left out."""
        line: dict[str, Any] = {"group": self.section, "label": self.label, "value": self.value}
        options = {"alert": self.alert, "tip": self.tip, "times": self.times}
        return line | {name: value for name, value in options.items() if value is not None}


ARCHIVE = "Archive"
SECTOR_KIB = 4
LAST_UPLOAD = "Last upload"
STORAGES = {"sd": "SD card", "flash": "internal flash", "none": "none"}
LOSSES = {
    BoardAlert.WRITE_ERRORS: "Write errors",
    BoardAlert.OVERWRITTEN: "Overwritten before upload",
    BoardAlert.RECORDS_LOST: "Records lost",
}


def megabytes(sectors: int) -> str:
    """A number of archive sectors in MB."""
    return f"{sectors * SECTOR_KIB / 1024:.1f}"


def archive_facts(status: BoardStatus, upload: UploadRun | None, now: float) -> list[Fact]:
    """The recording kept by the board: where it is, what is left to send, what was lost."""
    return [
        *(_storage_facts(status) if status.archive else []),
        Fact(ARCHIVE, "Waiting for the NAS", f"{megabytes(status.unsent_sectors)} MB"),
        *_upload_facts(status, upload, now),
        *_loss_facts(status),
    ]


def _storage_facts(status: BoardStatus) -> list[Fact]:
    failed = BoardAlert.ARCHIVE_FAILED.count_in(status.content) > 0
    facts = [Fact(ARCHIVE, "Storage", _storage_text(status), alert=failed)]
    size = status.archive.count("card_mb")
    if status.archive.get("store") == "sd" and size:
        facts.append(Fact(ARCHIVE, "Card size", f"{size / 1024:.1f} GB"))
    return facts


def _storage_text(status: BoardStatus) -> str:
    storage = str(status.archive.get("store", "–"))
    text = STORAGES.get(storage, storage)
    card = status.archive.get("sd")
    if storage != "sd" and card not in (None, "none"):  # fallback to the internal memory: say why
        text += f" (SD card {card})"
    state = status.archive.get("state")
    if state not in (None, "ready"):
        text += f", {state}"
    return text


def _upload_facts(status: BoardStatus, upload: UploadRun | None, now: float) -> list[Fact]:
    if status.state(now) is BoardState.UPLOADING:
        return [Fact(ARCHIVE, LAST_UPLOAD, "in progress")]
    if upload is None:
        return []
    sent = f"{megabytes(upload.sent_sectors)} MB in {lasting(upload.ended - upload.started)}"
    left = f"{megabytes(upload.left_sectors)} MB left" if upload.left_sectors else "all sent"
    network = f" ({upload.network})" if upload.network else ""
    return [Fact(ARCHIVE, LAST_UPLOAD, "{at:day}", tip=f"{sent}, {left}{network}", times={"at": upload.ended})]


def _loss_facts(status: BoardStatus) -> list[Fact]:
    counts = {label: loss.count_in(status.content) for loss, label in LOSSES.items()}
    return [Fact(ARCHIVE, label, f"{count:,}", alert=count > 0) for label, count in counts.items()]


BOARD = "Board"
CPU_TIP = "CPU: core 0 / core 1; peak: busiest second"
RESTARTS = {  # `reset` of the status: text, fault or not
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


def board_facts(content: StatusBlock) -> list[Fact]:
    """The health of the board itself: memory, processor, last restart, last error."""
    return [
        *_memory_facts(content),
        *_processor_facts(content),
        *_restart_facts(content),
        Fact(BOARD, "Last error", str(content.get("last_error") or "none")),
    ]


def _memory_facts(content: StatusBlock) -> list[Fact]:
    """Nothing for a firmware that does not report its memory."""
    heap = content.block("heap")
    if "internal_free" not in heap:
        return []
    refused = heap.count("refused")
    return [
        Fact(BOARD, "RAM free", f"{heap.count('internal_free') // 1024} KiB"),
        Fact(BOARD, "RAM free, lowest", f"{heap.count('internal_min') // 1024} KiB"),
        *([Fact(BOARD, "Allocations refused", str(refused), alert=True)] if refused else []),
    ]


def _processor_facts(content: StatusBlock) -> list[Fact]:
    """Nothing for a firmware that does not report its load."""
    facts = []
    for phase in ("capture", "link"):
        if load := content.block("cpu").block(phase):
            mean, peak = _per_core(load.get("load_permille")), _per_core(load.get("peak_permille"))
            facts += [
                Fact(BOARD, f"CPU {phase}, mean", mean),
                Fact(BOARD, f"CPU {phase}, peak", peak),
            ]
    if facts:
        facts[-1] = dataclasses.replace(facts[-1], tip=CPU_TIP)
    return facts


def _per_core(permille: Any) -> str:
    """`[core 0, core 1]` in thousandths, as "12 / 3 %"."""
    if not (isinstance(permille, list) and len(permille) == 2 and all(type(load) is int for load in permille)):
        return "–"
    return f"{permille[0] / 10:.0f} / {permille[1] / 10:.0f} %"


def _restart_facts(content: StatusBlock) -> list[Fact]:
    cause = content.get("reset")
    if not isinstance(cause, str):
        return [Fact(BOARD, "Last restart", "–")]
    text, fault = RESTARTS.get(cause, (cause, False))
    crash = content.block("crash")
    reason, backtrace = crash.get("reason"), crash.get("backtrace")
    if isinstance(reason, str) and reason:
        text += f": {reason}"
    facts = [Fact(BOARD, "Last restart", text, alert=fault)]
    if isinstance(backtrace, list) and backtrace:
        facts.append(Fact(BOARD, "Crash backtrace", " ".join(str(address) for address in backtrace)))
    return facts


BUS = "Bus"
FAULTS = {BoardAlert.BUS_OFF: "Bus-off events", BoardAlert.FRAMES_DROPPED: "Dropped frames"}
POLL_FAULTS = {
    "pauses": "Polls paused",  # requests that had answered, then stopped
    "unsent": "Polls not sent",  # requests the CAN driver refused
}


def bus_facts(status: BoardStatus) -> list[Fact]:
    """What the board did on the car's bus since it started: frames received, faults, requests to the engine
    computer."""
    phase = status.phase
    return [
        Fact(BUS, "Mode", str(status.content.get("mode", "–"))),
        *([Fact(BUS, "Phase", phase)] if phase else []),
        Fact(BUS, "Captures", f"{status.content.count('captures'):,}"),
        Fact(BUS, "Frames", f"{status.content.count('frames'):,}"),
        *_fault_facts(status),
        *_poll_facts(status),
    ]


def _fault_facts(status: BoardStatus) -> list[Fact]:
    counts = {label: fault.count_in(status.content) for fault, label in FAULTS.items()}
    return [Fact(BUS, label, f"{count:,}", alert=count > 0) for label, count in counts.items()]


def _poll_facts(status: BoardStatus) -> list[Fact]:
    poll = status.content.block("poll")
    counts = {label: poll.count(field) for field, label in POLL_FAULTS.items()}
    return [
        Fact(BUS, "Poll answers", f"{poll.count('answers'):,} / {poll.count('requests'):,}"),
        Fact(BUS, "Poll timeouts", f"{poll.count('timeouts'):,}"),
        *(Fact(BUS, label, f"{count:,}") for label, count in counts.items() if count),
    ]


FIRMWARE = "Firmware"


def firmware_facts(content: StatusBlock) -> list[Fact]:
    """What runs on the board: firmware version, update under way, poll list, settings."""
    return [
        Fact(FIRMWARE, "Version", str(content.get("firmware", "–"))),
        *_update_facts(content),
        Fact(FIRMWARE, "Poll list", f"{content.get('defs', '–')}{_poll_list_origin(content)}"),
        *_settings_facts(content),
    ]


def _poll_list_origin(content: StatusBlock) -> str:
    source = content.block("plan").get("source")
    if not source:
        return ""
    return " (NAS)" if source == "nas" else " (firmware)"


def _update_facts(content: StatusBlock) -> list[Fact]:
    """Nothing for a firmware that cannot be updated over the air."""
    update = content.block("ota")
    if not update:
        return []
    parts = [str(update.get("last") or "–")]
    if update.get("pending") is True:
        parts.append("this image not confirmed yet")
    if update.get("offered") is True:
        parts.append("new image waiting, sleep held")
    rejected = update.get("rejected")
    rolled_back = isinstance(rejected, str) and bool(rejected)
    if rolled_back:
        parts.append(f"{rejected} rolled back")
    return [Fact(FIRMWARE, "Update", ", ".join(parts), alert=rolled_back)]


def _settings_facts(content: StatusBlock) -> list[Fact]:
    """Nothing for a firmware that does not take its settings from the NAS."""
    settings = content.block("config")
    if not settings:
        return []
    applied, stored = settings.get("applied"), settings.get("stored")
    text = f"{applied} (NAS)" if applied else "provisioning only"
    if stored and stored != applied:
        text += f", {stored} at next restart"
    return [Fact(FIRMWARE, "Settings", text)]


LINK = "Link"
NEXT_WAKE_UP = "Next wake-up"
NO_WAKE_UP = {  # by phase
    "capture": "6 h after the trip",
    "bridge": "none, computer on the USB",
    "updating": "after the update restart",
}


def link_facts(status: BoardStatus, now: float) -> list[Fact]:
    """The link between the board and the NAS: last contact, next wake-up, Wi-Fi, uploads."""
    content = status.content
    signal = f"{content.count('rssi')} dBm" if content.count("rssi") else "–"
    return [
        Fact(LINK, "Last contact", ago(status.age(now))),
        *_wake_up_facts(status, now),
        Fact(LINK, "Wi-Fi signal", signal),
        Fact(LINK, "Uploads", f"{content.count('archive_uploads_ok'):,}"),
        Fact(LINK, "Uploads failed", f"{content.count('archive_uploads_failed'):,}"),
    ]


def _wake_up_facts(status: BoardStatus, now: float) -> list[Fact]:
    wake_up = NextWakeUp.after(status, now)
    if wake_up is None:
        reason = NO_WAKE_UP.get(status.phase)
        return [Fact(LINK, NEXT_WAKE_UP, reason)] if reason else []
    facts = [_next_wake_up(now, wake_up)]
    lowest = f"{SCHEDULED_MIN_MV / 1000:.1f} V"
    if wake_up.missed:
        reasons = f"a trip, a known Wi-Fi out of reach, battery below {lowest} or the battery guard"
        facts.append(Fact(LINK, "Wake-ups without contact", str(wake_up.missed), tip=reasons))
    if wake_up.low_battery_mv is not None:
        volts = f"{wake_up.low_battery_mv / 1000:.1f} V"
        facts.append(Fact(LINK, "Battery at wake-up", volts, tip=f"no scheduled wake-up below {lowest}"))
    return facts


def _next_wake_up(now: float, wake_up: NextWakeUp) -> Fact:
    delay = ahead(wake_up.earliest - now)
    if wake_up.is_exact:
        return Fact(LINK, NEXT_WAKE_UP, f"{{at}} ({delay})", times={"at": wake_up.earliest})
    times = {"at": wake_up.earliest, "until": wake_up.latest}
    return Fact(LINK, NEXT_WAKE_UP, f"{{at}} – {{until}} ({delay})", times=times)


ALERTS = {
    BoardAlert.ARCHIVE_FAILED: "archive failed",
    BoardAlert.WRITE_ERRORS: "archive write errors",
    BoardAlert.OVERWRITTEN: "unsent data overwritten",
    BoardAlert.RECORDS_LOST: "records lost",
    BoardAlert.BUS_OFF: "CAN bus-off",
    BoardAlert.FRAMES_DROPPED: "frames dropped",
}


def present_board(status: BoardStatus | None, upload: UploadRun | None, now: float) -> dict[str, Any]:
    """What the page displays of the board at `now`: a state, a sentence, details by section.

    `status` is None as long as the board has not sent anything.
    """
    if status is None:
        return {"state": BoardState.NEVER, "label": "Board: no contact yet", "age": "", "facts": []}
    facts = [
        *link_facts(status, now),
        *archive_facts(status, upload, now),
        *bus_facts(status),
        *board_facts(status.content),
        *firmware_facts(status.content),
    ]
    return {
        "state": status.state(now),
        "label": f"Board: {_sentence(status, now)}",
        "age": ago(status.age(now)),
        "facts": [fact.to_json() for fact in facts],
    }


def _sentence(status: BoardStatus, now: float) -> str:
    state = status.state(now)
    if state is BoardState.UPLOADING:
        done, total = status.content.count("upload_done"), status.content.count("upload_total")
        progress = f" {megabytes(done)} of {megabytes(total)} MB" if total else ""
        return f"uploading{progress}"
    if status.alert is not None:
        return ALERTS[status.alert]
    if state is BoardState.WAITING:
        return f"{megabytes(status.unsent_sectors)} MB waiting"
    return "all sent"


def get_board(last_status: BoardStatusRepository, uploads: UploadHistory, request: Request) -> Response:
    """`GET /api/board`: the state of the board, as the dashboard shows it."""
    return Response.revalidated_json(request, present_board(last_status.read(), uploads.last_upload(), time.time()))
