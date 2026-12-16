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


class Block:
    """One object of the status, read without trusting it: any field can be missing or wrong."""

    def __init__(self, values: Any) -> None:
        self.values: dict[str, Any] = values if isinstance(values, dict) else {}

    def __bool__(self) -> bool:
        return bool(self.values)

    def __contains__(self, key: str) -> bool:
        return key in self.values

    def get(self, key: str, default: Any = None) -> Any:
        """The field as received, `default` if missing."""
        return self.values.get(key, default)

    def block(self, key: str | None) -> Block:
        """The object under `key`, empty if it is not one; None: this one."""
        return self if key is None else Block(self.values.get(key))

    def count(self, key: str) -> int:
        """The field as a whole number, 0 otherwise."""
        value = self.values.get(key)
        return value if isinstance(value, int) and not isinstance(value, bool) else 0


class BoardReport:
    """The board's last status as the dashboard shows it: a state, a label, and facts by section."""

    def __init__(self, status: dict[str, Any], now: float) -> None:
        self.status = Block(status)
        self.archive = self.status.block("archive")
        self.now = now
        try:
            self.received: float | None = datetime.fromisoformat(status["received"]).timestamp()
        except (KeyError, TypeError, ValueError):
            self.received = None
        self.age = None if self.received is None else max(0.0, now - self.received)

    @staticmethod
    def read(path: Path) -> dict[str, Any] | None:
        """Last status sent by the board, None if missing or unreadable."""
        try:
            status = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return status if isinstance(status, dict) else None

    @classmethod
    def summarize(cls, status: dict[str, Any] | None, now: float) -> dict[str, Any]:
        """The board's state, label and facts."""
        if status is None:
            return {"state": NEVER, "label": "Board: no contact yet", "age": "", "facts": []}
        return cls(status, now)._summary()

    def _summary(self) -> dict[str, Any]:
        state, label = self._state()
        return {"state": state, "label": label, "age": age_text(self.age), "facts": self._facts()}

    # --------------------------------------------------------------------- texts ----

    @staticmethod
    def _fact(group: str, label: str, value: str, **extra: Any) -> dict[str, Any]:
        """One line of the details: its section, its name, its value (a number with its unit when it is one)."""
        return {"group": group, "label": label, "value": value, **extra}

    @staticmethod
    def _mb(sectors: int) -> str:
        return f"{sectors * SECTOR_KIB / 1024:.1f}"

    @staticmethod
    def _percent_pair(value: Any) -> str:
        """`[core 0, core 1]` in thousandths → "12 / 3 %"."""
        if not (isinstance(value, list) and len(value) == 2 and all(type(v) is int for v in value)):
            return "–"
        return f"{value[0] / 10:.0f} / {value[1] / 10:.0f} %"

    @staticmethod
    def _origin(source: Any) -> str:
        """Where a list comes from, in words."""
        if not source:
            return ""
        return " (NAS)" if source == "nas" else " (firmware)"

    # --------------------------------------------------------------------- state ----

    def _state(self) -> tuple[str, str]:
        fresh = self.age is not None and self.age < UPLOAD_STALE_SECONDS
        if self.status.get("state") == "uploading" and fresh:
            done, total = self.status.count("upload_done"), self.status.count("upload_total")
            progress = f" {self._mb(done)} of {self._mb(total)} MB" if total else ""
            return UPLOADING, f"Board: uploading{progress}"
        if self._archive_failed():
            return ALERT, "Board: archive failed"
        for (block, key), short, _, _ in ALERTS:
            if self.status.block(block).count(key):
                return ALERT, f"Board: {short}"
        unsent = self.archive.count("unsent")
        if unsent:
            return WAITING, f"Board: {self._mb(unsent)} MB waiting"
        return OK, "Board: all sent"

    def _archive_failed(self) -> bool:
        """Nothing is kept: neither microSD nor usable internal memory."""
        return self.archive.get("state") == "failed"

    # --------------------------------------------------------------------- facts ----

    def _facts(self) -> list[dict[str, Any]]:
        phase = self.status.get("phase")
        rssi = self.status.get("rssi")
        origin = self._origin(self.status.block("plan").get("source"))
        return [
            self._fact(LINK, "Last contact", age_text(self.age)),
            *self._wake_facts(),
            self._fact(LINK, "Wi-Fi signal", f"{rssi} dBm" if self.status.count("rssi") else "–"),
            self._fact(LINK, "Uploads", f"{self.status.count('archive_uploads_ok'):,}"),
            self._fact(LINK, "Uploads failed", f"{self.status.count('archive_uploads_failed'):,}"),
            *(self._store_facts() if self.archive else []),
            self._fact(ARCHIVE, "Waiting for the NAS", f"{self._mb(self.archive.count('unsent'))} MB"),
            *self._alert_facts(ARCHIVE),
            self._fact(BUS, "Mode", str(self.status.get("mode", "–"))),
            *([self._fact(BUS, "Phase", phase)] if isinstance(phase, str) and phase else []),
            self._fact(BUS, "Captures", f"{self.status.count('captures'):,}"),
            self._fact(BUS, "Frames", f"{self.status.count('frames'):,}"),
            *self._alert_facts(BUS),
            *self._poll_facts(),
            *self._heap_facts(),
            *self._cpu_facts(),
            *self._reset_facts(),
            self._fact(BOARD, "Last error", str(self.status.get("last_error") or "none")),
            self._fact(FIRMWARE, "Version", str(self.status.get("firmware", "–"))),
            *([fact] if (fact := self._update_fact()) else []),
            self._fact(FIRMWARE, "Poll list", f"{self.status.get('defs', '–')}{origin}"),
            *([fact] if (fact := self._config_fact()) else []),
        ]

    def _wake_facts(self) -> list[dict[str, Any]]:
        """Next scheduled wake-up, from the last status: `times` holds the instants (Unix seconds) that the interface
        puts in `value` at `{at}` and `{until}`, in local time. Nothing for a firmware that does not send its phase."""
        phase = self.status.get("phase")
        if not isinstance(phase, str) or not phase:
            return []
        if phase in NO_WAKE:
            return [self._fact(LINK, WAKE_LABEL, NO_WAKE[phase])]
        if self.received is None:
            return []
        # On a scheduled wake-up with nothing left to send, the board falls asleep right after its status. Otherwise
        # the bus fell silent before the status (a capture stops any connection), so sleep comes at most
        # SLEEP_DELAY_SECONDS after it, HOLD_MAX_SECONDS more while data waits for the NAS.
        if self.archive.count("unsent"):
            spread = SLEEP_DELAY_SECONDS + HOLD_MAX_SECONDS
        else:
            spread = 0 if phase == "scheduled" else SLEEP_DELAY_SECONDS
        # Wake-up k (from 0) falls between first + k periods and SLEEP_DELAY_SECONDS more per wake-up before it: one
        # that could not reach the NAS stays awake up to that long (Wi-Fi scan). Unseen once UNSEEN_AFTER_SECONDS past
        # its end.
        first = self.received + SCHEDULED_SECONDS
        late = self.now - first - spread - UNSEEN_AFTER_SECONDS
        unseen = max(0, math.ceil(late / (SCHEDULED_SECONDS + SLEEP_DELAY_SECONDS)))
        at = first + unseen * SCHEDULED_SECONDS
        until = at + spread + unseen * SLEEP_DELAY_SECONDS
        when = "{at}" if until == at else "{at} – {until}"
        times = {"at": at} if until == at else {"at": at, "until": until}
        facts = [self._fact(LINK, WAKE_LABEL, f"{when} ({in_text(at - self.now)})", times=times)]
        if unseen:
            floor = f"{SCHEDULED_MIN_MV / 1000:.1f} V"
            why = f"a trip, a known Wi-Fi out of reach, battery below {floor} or the battery guard"
            facts.append(self._fact(LINK, "Wake-ups without contact", str(unseen), tip=why))
        mv = self.status.block("sleep").get("wake_mv")
        if phase == "scheduled" and type(mv) is int and mv < LOW_BATTERY_MV:
            tip = f"no scheduled wake-up below {SCHEDULED_MIN_MV / 1000:.1f} V"
            facts.append(self._fact(LINK, "Battery at wake-up", f"{mv / 1000:.1f} V", tip=tip))
        return facts

    def _store_facts(self) -> list[dict[str, Any]]:
        store = str(self.archive.get("store", "–"))
        value = STORES.get(store, store)
        sd = self.archive.get("sd")
        if store != "sd" and sd not in (None, "none"):  # fallback to internal memory: say why
            value += f" (SD card {sd})"
        if self.archive.get("state") not in (None, "ready"):
            value += f", {self.archive.get('state')}"
        facts = [self._fact(ARCHIVE, "Storage", value, alert=self._archive_failed())]
        size = self.archive.count("card_mb")
        if store == "sd" and size:
            facts.append(self._fact(ARCHIVE, "Card size", f"{size / 1024:.1f} GB"))
        return facts

    def _alert_facts(self, group: str) -> list[dict[str, Any]]:
        facts = []
        for (block, key), _, section, label in ALERTS:
            if section == group:
                count = self.status.block(block).count(key)
                facts.append(self._fact(group, label, f"{count:,}", alert=count > 0))
        return facts

    def _poll_facts(self) -> list[dict[str, Any]]:
        """Polling since the board started: answers, silences, and what only happens on a fault (requests that had
        answered put on pause, requests the CAN driver refused)."""
        poll = self.status.block("poll")
        facts = [
            self._fact(BUS, "Poll answers", f"{poll.count('answers'):,} / {poll.count('requests'):,}"),
            self._fact(BUS, "Poll timeouts", f"{poll.count('timeouts'):,}"),
        ]
        for key, label in (("pauses", "Polls paused"), ("unsent", "Polls not sent")):
            if count := poll.count(key):
                facts.append(self._fact(BUS, label, f"{count:,}"))
        return facts

    def _heap_facts(self) -> list[dict[str, Any]]:
        """Internal RAM of the board: free now, lowest since boot, refused allocations (an alert). Nothing for a
        firmware that does not send it."""
        heap = self.status.block("heap")
        if "internal_free" not in heap:
            return []
        facts = [
            self._fact(BOARD, "RAM free", f"{heap.count('internal_free') // 1024} KiB"),
            self._fact(BOARD, "RAM free, lowest", f"{heap.count('internal_min') // 1024} KiB"),
        ]
        if refused := heap.count("refused"):
            facts.append(self._fact(BOARD, "Allocations refused", str(refused), alert=True))
        return facts

    def _cpu_facts(self) -> list[dict[str, Any]]:
        """CPU load of each core since boot, by phase: mean and busiest second. Nothing for a firmware that does not
        send it."""
        cpu = self.status.block("cpu")
        facts = []
        for phase in ("capture", "link"):
            if block := cpu.block(phase):
                facts += [
                    self._fact(BOARD, f"CPU {phase}, mean", self._percent_pair(block.get("load_permille"))),
                    self._fact(BOARD, f"CPU {phase}, peak", self._percent_pair(block.get("peak_permille"))),
                ]
        if facts:
            facts[-1]["tip"] = "CPU: core 0 / core 1; peak: busiest second"
        return facts

    def _reset_facts(self) -> list[dict[str, Any]]:
        reset = self.status.get("reset")
        if not isinstance(reset, str):
            return [self._fact(BOARD, "Last restart", "–")]
        text, fault = RESETS.get(reset, (reset, False))
        crash = self.status.block("crash")
        reason = crash.get("reason")
        if isinstance(reason, str) and reason:
            text += f": {reason}"
        facts = [self._fact(BOARD, "Last restart", text, alert=fault)]
        backtrace = crash.get("backtrace")
        if isinstance(backtrace, list) and backtrace:
            facts.append(self._fact(BOARD, "Crash backtrace", " ".join(str(pc) for pc in backtrace)))
        return facts

    def _update_fact(self) -> dict[str, Any] | None:
        """Firmware update over the air (firmware/main/ota.c): a rolled-back image is an alert."""
        ota = self.status.block("ota")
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
        return self._fact(FIRMWARE, "Update", ", ".join(parts), alert=rolled_back)

    def _config_fact(self) -> dict[str, Any] | None:
        config = self.status.block("config")
        if not config:
            return None  # firmware without NAS settings
        applied, stored = config.get("applied"), config.get("stored")
        value = f"{applied} (NAS)" if applied else "provisioning only"
        if stored and stored != applied:
            value += f", {stored} at next restart"
        return self._fact(FIRMWARE, "Settings", value)
