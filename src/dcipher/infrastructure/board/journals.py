"""What the NAS keeps of the board's messages: last status, boots, wake-ups, memory."""

import json
from pathlib import Path
from typing import Any

from ...domain.board.status import BoardStatus, StatusBlock
from ...domain.board.uploads import UploadRun
from ...domain.board.wakes import WakeRecord
from ...domain.dating import ClockCalibration
from ..files import AtomicFile, JsonLinesFile


class DeviceStatusFile:
    """The last status of the board, alone in its file (`device.json`)."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def read(self) -> BoardStatus | None:
        """The last status kept, None if the file is missing or damaged."""
        try:
            content = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return BoardStatus(StatusBlock(content)) if isinstance(content, dict) else None

    def save(self, status: BoardStatus) -> None:
        """Keeps `status` in place of the previous one."""
        AtomicFile(self.path).write(json.dumps(status.content.values, ensure_ascii=False, indent=1).encode())


BOOT_FIELDS = ("received", "boot", "uptime_ms", "reset", "crash", "sleep", "firmware")


class BootJournal:
    """One line per boot of the board (`boots.jsonl`): why it restarted stays readable after the next wake-up."""

    def __init__(self, path: Path) -> None:
        self._file = JsonLinesFile(path)

    def add(self, status: BoardStatus) -> None:
        """Adds the line of the boot this status comes from."""
        self._file.add(status.content.only(BOOT_FIELDS).values)


END_BYTES = 256 * 1024  # over a month of a parked car, or a week of daily trips
MEMORY_FIELDS = (
    "received",
    "boot",
    "uptime_ms",
    "reset",
    "phase",
    "frames",
    "captures",
    "poll",
    "state",
    "upload_done",
    "upload",
    "rssi",
    "ssid",
    "relay",
    "heap",
    "cpu",
    "last_error",
    "archive_uploads_ok",
    "archive_uploads_failed",
    "archive_lost",
    "ota",
)


class HeapJournal:
    """One line per status that reports the internal RAM (`heap.jsonl`).

    The board sends one every 30 s while connected, which dates each low point of the memory. What it was doing goes
    with it: a failed upload recovered by a second attempt, or a wake-up that recorded nothing, would otherwise leave no
    trace.
    """

    def __init__(self, path: Path) -> None:
        self._file = JsonLinesFile(path)

    def add(self, status: BoardStatus) -> None:
        """Adds the line of this status, with the sectors left to send (`unsent`)."""
        line = status.content.only(MEMORY_FIELDS)
        if "unsent" in status.archive:
            line = line.with_fields(unsent=status.archive.get("unsent"))
        self._file.add(line.values)

    def last_upload(self) -> UploadRun | None:
        """The last upload, finished or not; None if the end of the file tells none."""
        return UploadRun.latest([self._status(line) for line in self._file.read_end(END_BYTES)])

    @staticmethod
    def _status(line: dict[str, Any]) -> BoardStatus:
        """The status a line was drawn from, its archive reduced to what the line keeps."""
        archive = {"unsent": line["unsent"]} if "unsent" in line else {}
        return BoardStatus(StatusBlock({**line, "archive": archive}))


class WakeJournal:
    """One line per boot of the board (`wakes.jsonl`), in the order the NAS first heard of them."""

    def __init__(self, path: Path) -> None:
        self._file = JsonLinesFile(path)

    def save(self, records: list[WakeRecord], received: str) -> int | None:
        """Keeps the records that say something new; returns the highest sequence number received, None without any."""
        if not records:
            return None
        journal = self._read()
        changed = False
        for record in records:
            kept = journal.get(record.boot)
            if kept is None or record.replaces(kept):
                journal[record.boot] = record.dated(received, kept)
                changed = True
        if changed:
            self._file.replace([record.content.values for record in journal.values()])
        return max(record.sequence for record in records)

    def _read(self) -> dict[int, WakeRecord]:
        """The records already kept, by boot."""
        records = [WakeRecord(StatusBlock(line)) for line in self._file.read()]
        return {record.boot: record for record in records if record.has_boot}


SEED_OFFSET_S = 1465097376.7  # starting value, drawn from captures dated by the laptop


class ClockCalibrationFile:
    """The last calibration of the vehicle's minute counter (`clock.json`)."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def read(self) -> ClockCalibration:
        """The calibration kept; the starting value in place of what is missing or damaged."""
        try:
            content = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            content = None
        return ClockCalibration(
            self._number(content, "offset_s", SEED_OFFSET_S), int(self._number(content, "minutes", 0))
        )

    def save(self, calibration: ClockCalibration) -> None:
        """Keeps `calibration` in place of the previous one."""
        content = {"offset_s": calibration.offset_s, "minutes": calibration.minutes}
        AtomicFile(self.path).write(json.dumps(content).encode())

    @staticmethod
    def _number(content: Any, key: str, default: float) -> float:
        try:
            return float(content[key])
        except (ValueError, KeyError, TypeError):
            return default
