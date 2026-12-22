"""The board's details: what the browser shows about its last status."""

from __future__ import annotations

import dataclasses
import time
from dataclasses import dataclass
from typing import Any

from ...application.board import ShowBoardStatus
from ...domain.board.status import BoardAlert, BoardState, BoardStatus
from ...domain.board.uploads import UploadRun
from ...domain.board.wakes import SCHEDULED_MIN_MV, NextWakeUp
from ..http.messages import Request, Response

MINUTE = 60
HOUR = 3600
DAY = 86400


class DelayText:
    """Writes a delay the way one says it."""

    @staticmethod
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

    @staticmethod
    def lasting(seconds: float) -> str:
        """A duration to the nearest minute: "under 1 min", "15 min"."""
        return "under 1 min" if seconds < MINUTE else f"{round(seconds / MINUTE)} min"

    @staticmethod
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


class ArchiveFacts:
    """The recording kept by the board: where it is, what is left to send, what was lost."""

    def __init__(self, status: BoardStatus, upload: UploadRun | None, now: float) -> None:
        self._status = status
        self._archive = status.archive
        self._upload = upload
        self._now = now

    @staticmethod
    def megabytes(sectors: int) -> str:
        """A number of archive sectors in MB."""
        return f"{sectors * SECTOR_KIB / 1024:.1f}"

    def facts(self) -> list[Fact]:
        """The lines of the section."""
        return [
            *(self._storage_facts() if self._archive else []),
            Fact(ARCHIVE, "Waiting for the NAS", f"{self.megabytes(self._status.unsent_sectors)} MB"),
            *self._upload_facts(),
            *self._loss_facts(),
        ]

    def _storage_facts(self) -> list[Fact]:
        failed = BoardAlert.ARCHIVE_FAILED.count_in(self._status.content) > 0
        facts = [Fact(ARCHIVE, "Storage", self._storage_text(), alert=failed)]
        size = self._archive.count("card_mb")
        if self._archive.get("store") == "sd" and size:
            facts.append(Fact(ARCHIVE, "Card size", f"{size / 1024:.1f} GB"))
        return facts

    def _storage_text(self) -> str:
        storage = str(self._archive.get("store", "–"))
        text = STORAGES.get(storage, storage)
        card = self._archive.get("sd")
        if storage != "sd" and card not in (None, "none"):  # fallback to the internal memory: say why
            text += f" (SD card {card})"
        state = self._archive.get("state")
        if state not in (None, "ready"):
            text += f", {state}"
        return text

    def _upload_facts(self) -> list[Fact]:
        if self._status.state(self._now) is BoardState.UPLOADING:
            return [Fact(ARCHIVE, LAST_UPLOAD, "in progress")]
        upload = self._upload
        if upload is None:
            return []
        sent = f"{self.megabytes(upload.sent_sectors)} MB in {DelayText.lasting(upload.ended - upload.started)}"
        left = f"{self.megabytes(upload.left_sectors)} MB left" if upload.left_sectors else "all sent"
        network = f" ({upload.network})" if upload.network else ""
        return [Fact(ARCHIVE, LAST_UPLOAD, "{at:day}", tip=f"{sent}, {left}{network}", times={"at": upload.ended})]

    def _loss_facts(self) -> list[Fact]:
        counts = {label: loss.count_in(self._status.content) for loss, label in LOSSES.items()}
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


class BoardFacts:
    """The health of the board itself: memory, processor, last restart, last error."""

    def __init__(self, status: BoardStatus) -> None:
        self._content = status.content

    def facts(self) -> list[Fact]:
        """The lines of the section."""
        return [
            *self._memory_facts(),
            *self._processor_facts(),
            *self._restart_facts(),
            Fact(BOARD, "Last error", str(self._content.get("last_error") or "none")),
        ]

    def _memory_facts(self) -> list[Fact]:
        """Nothing for a firmware that does not report its memory."""
        heap = self._content.block("heap")
        if "internal_free" not in heap:
            return []
        refused = heap.count("refused")
        return [
            Fact(BOARD, "RAM free", f"{heap.count('internal_free') // 1024} KiB"),
            Fact(BOARD, "RAM free, lowest", f"{heap.count('internal_min') // 1024} KiB"),
            *([Fact(BOARD, "Allocations refused", str(refused), alert=True)] if refused else []),
        ]

    def _processor_facts(self) -> list[Fact]:
        """Nothing for a firmware that does not report its load."""
        facts = []
        for phase in ("capture", "link"):
            if load := self._content.block("cpu").block(phase):
                mean, peak = self._per_core(load.get("load_permille")), self._per_core(load.get("peak_permille"))
                facts += [
                    Fact(BOARD, f"CPU {phase}, mean", mean),
                    Fact(BOARD, f"CPU {phase}, peak", peak),
                ]
        if facts:
            facts[-1] = dataclasses.replace(facts[-1], tip=CPU_TIP)
        return facts

    @staticmethod
    def _per_core(permille: Any) -> str:
        """`[core 0, core 1]` in thousandths, as "12 / 3 %"."""
        if not (isinstance(permille, list) and len(permille) == 2 and all(type(load) is int for load in permille)):
            return "–"
        return f"{permille[0] / 10:.0f} / {permille[1] / 10:.0f} %"

    def _restart_facts(self) -> list[Fact]:
        cause = self._content.get("reset")
        if not isinstance(cause, str):
            return [Fact(BOARD, "Last restart", "–")]
        text, fault = RESTARTS.get(cause, (cause, False))
        crash = self._content.block("crash")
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


class BusFacts:
    """What the board did on the car's bus since it started: frames heard, faults, requests to the engine computer."""

    def __init__(self, status: BoardStatus) -> None:
        self._status = status
        self._content = status.content

    def facts(self) -> list[Fact]:
        """The lines of the section."""
        phase = self._status.phase
        return [
            Fact(BUS, "Mode", str(self._content.get("mode", "–"))),
            *([Fact(BUS, "Phase", phase)] if phase else []),
            Fact(BUS, "Captures", f"{self._content.count('captures'):,}"),
            Fact(BUS, "Frames", f"{self._content.count('frames'):,}"),
            *self._fault_facts(),
            *self._poll_facts(),
        ]

    def _fault_facts(self) -> list[Fact]:
        counts = {label: fault.count_in(self._content) for fault, label in FAULTS.items()}
        return [Fact(BUS, label, f"{count:,}", alert=count > 0) for label, count in counts.items()]

    def _poll_facts(self) -> list[Fact]:
        poll = self._content.block("poll")
        counts = {label: poll.count(field) for field, label in POLL_FAULTS.items()}
        return [
            Fact(BUS, "Poll answers", f"{poll.count('answers'):,} / {poll.count('requests'):,}"),
            Fact(BUS, "Poll timeouts", f"{poll.count('timeouts'):,}"),
            *(Fact(BUS, label, f"{count:,}") for label, count in counts.items() if count),
        ]


FIRMWARE = "Firmware"


class FirmwareFacts:
    """What runs on the board: firmware version, update under way, poll list, settings."""

    def __init__(self, status: BoardStatus) -> None:
        self._content = status.content

    def facts(self) -> list[Fact]:
        """The lines of the section."""
        return [
            Fact(FIRMWARE, "Version", str(self._content.get("firmware", "–"))),
            *self._update_facts(),
            Fact(FIRMWARE, "Poll list", f"{self._content.get('defs', '–')}{self._poll_list_origin()}"),
            *self._settings_facts(),
        ]

    def _poll_list_origin(self) -> str:
        source = self._content.block("plan").get("source")
        if not source:
            return ""
        return " (NAS)" if source == "nas" else " (firmware)"

    def _update_facts(self) -> list[Fact]:
        """Nothing for a firmware that cannot be updated over the air."""
        update = self._content.block("ota")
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

    def _settings_facts(self) -> list[Fact]:
        """Nothing for a firmware that does not take its settings from the NAS."""
        settings = self._content.block("config")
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


class LinkFacts:
    """The link between the board and the NAS: last contact, next wake-up, Wi-Fi, uploads."""

    def __init__(self, status: BoardStatus, now: float) -> None:
        self._status = status
        self._now = now

    def facts(self) -> list[Fact]:
        """The lines of the section."""
        content = self._status.content
        signal = f"{content.count('rssi')} dBm" if content.count("rssi") else "–"
        return [
            Fact(LINK, "Last contact", DelayText.ago(self._status.age(self._now))),
            *self._wake_up_facts(),
            Fact(LINK, "Wi-Fi signal", signal),
            Fact(LINK, "Uploads", f"{content.count('archive_uploads_ok'):,}"),
            Fact(LINK, "Uploads failed", f"{content.count('archive_uploads_failed'):,}"),
        ]

    def _wake_up_facts(self) -> list[Fact]:
        wake_up = NextWakeUp.after(self._status, self._now)
        if wake_up is None:
            reason = NO_WAKE_UP.get(self._status.phase)
            return [Fact(LINK, NEXT_WAKE_UP, reason)] if reason else []
        facts = [self._next_wake_up(wake_up)]
        lowest = f"{SCHEDULED_MIN_MV / 1000:.1f} V"
        if wake_up.missed:
            reasons = f"a trip, a known Wi-Fi out of reach, battery below {lowest} or the battery guard"
            facts.append(Fact(LINK, "Wake-ups without contact", str(wake_up.missed), tip=reasons))
        if wake_up.low_battery_mv is not None:
            volts = f"{wake_up.low_battery_mv / 1000:.1f} V"
            facts.append(Fact(LINK, "Battery at wake-up", volts, tip=f"no scheduled wake-up below {lowest}"))
        return facts

    def _next_wake_up(self, wake_up: NextWakeUp) -> Fact:
        delay = DelayText.ahead(wake_up.earliest - self._now)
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


class BoardPresenter:
    """Turns the board's status into what the page displays: a state, a sentence, details by section."""

    def present(self, status: BoardStatus | None, upload: UploadRun | None, now: float) -> dict[str, Any]:
        """The page at `now`; `status` is None as long as the board has not sent anything."""
        if status is None:
            return {"state": BoardState.NEVER, "label": "Board: no contact yet", "age": "", "facts": []}
        state = status.state(now)
        return {
            "state": state,
            "label": f"Board: {self._sentence(status, state)}",
            "age": DelayText.ago(status.age(now)),
            "facts": [fact.to_json() for fact in self._details(status, upload, now)],
        }

    def _sentence(self, status: BoardStatus, state: BoardState) -> str:
        if state is BoardState.UPLOADING:
            done, total = status.content.count("upload_done"), status.content.count("upload_total")
            progress = f" {ArchiveFacts.megabytes(done)} of {ArchiveFacts.megabytes(total)} MB" if total else ""
            return f"uploading{progress}"
        if status.alert is not None:
            return ALERTS[status.alert]
        if state is BoardState.WAITING:
            return f"{ArchiveFacts.megabytes(status.unsent_sectors)} MB waiting"
        return "all sent"

    @staticmethod
    def _details(status: BoardStatus, upload: UploadRun | None, now: float) -> list[Fact]:
        return [
            *LinkFacts(status, now).facts(),
            *ArchiveFacts(status, upload, now).facts(),
            *BusFacts(status).facts(),
            *BoardFacts(status).facts(),
            *FirmwareFacts(status).facts(),
        ]


class BoardController:
    """Answers with the state of the board: `GET /api/board`."""

    def __init__(self, show_board_status: ShowBoardStatus, presenter: BoardPresenter) -> None:
        self._show_board_status = show_board_status
        self._presenter = presenter

    def get(self, request: Request) -> Response:
        """The state of the board, as the dashboard shows it."""
        status, upload = self._show_board_status.execute()
        return Response.revalidated_json(request, self._presenter.present(status, upload, time.time()))
