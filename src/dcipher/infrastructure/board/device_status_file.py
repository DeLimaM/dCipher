"""The file of the board's last status."""

import json
from pathlib import Path

from ...domain.board.board_status import BoardStatus
from ...domain.board.status_block import StatusBlock
from ..files.atomic_file import AtomicFile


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
