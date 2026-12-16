"""The history of the board's wake-ups."""

from pathlib import Path

from ...domain.board.status_block import StatusBlock
from ...domain.board.wake_record import WakeRecord
from ..files.json_lines_file import JsonLinesFile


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
        return {record.boot: record for record in records if record.is_readable}
