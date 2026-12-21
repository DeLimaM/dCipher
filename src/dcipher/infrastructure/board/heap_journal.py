"""The history of the board's internal RAM and uploads."""

from pathlib import Path
from typing import Any

from ...domain.board.board_status import BoardStatus
from ...domain.board.status_block import StatusBlock
from ...domain.board.upload_run import UploadRun
from ..files.json_lines_file import JsonLinesFile

END_BYTES = 256 * 1024  # over a month of a parked car, or a week of daily trips
FIELDS = (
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
        line = status.content.only(FIELDS)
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
