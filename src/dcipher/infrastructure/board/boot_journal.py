"""The history of the board's boots."""

from pathlib import Path

from ...domain.board.board_status import BoardStatus
from ..files.json_lines_file import JsonLinesFile

FIELDS = ("received", "boot", "uptime_ms", "reset", "crash", "sleep", "firmware")


class BootJournal:
    """One line per boot of the board (`boots.jsonl`): why it restarted stays readable after the next wake-up."""

    def __init__(self, path: Path) -> None:
        self._file = JsonLinesFile(path)

    def add(self, status: BoardStatus) -> None:
        """Adds the line of the boot this status comes from."""
        self._file.add(status.content.only(FIELDS).values)
