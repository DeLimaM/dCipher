"""The history of the board's internal RAM."""

from pathlib import Path

from ...domain.board.board_status import BoardStatus
from ..files.json_lines_file import JsonLinesFile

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
