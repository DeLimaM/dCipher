"""Actions on the state of the board."""

from typing import Protocol

from ..domain.board.served import BoardConfig, FirmwareImage
from ..domain.board.status import BoardStatus, StatusBlock
from ..domain.board.uploads import UploadRun
from ..domain.board.wakes import WakeRecord


class BoardConfigRepository(Protocol):
    """Gives the settings the board may receive."""

    def current(self) -> tuple[BoardConfig | None, str]:
        """(settings, "") ; (None, "") without any ; (None, error) if they are refused."""


class BoardJournal(Protocol):
    """Keeps a part of each status it is given, where the last status would erase it."""

    def add(self, status: BoardStatus) -> None:
        """Adds what this journal keeps of `status`."""


class BoardStatusRepository(Protocol):
    """Keeps the last status of the board."""

    def read(self) -> BoardStatus | None:
        """The last status kept, None if there is none or if it cannot be read."""

    def save(self, status: BoardStatus) -> None:
        """Keeps `status` in place of the previous one."""


class FirmwareRepository(Protocol):
    """Gives the image offered to the board over the air."""

    def current(self) -> tuple[FirmwareImage | None, str]:
        """(image, "") ; (None, "") without any ; (None, error) if it is refused."""


class UploadHistory(Protocol):
    """Remembers how the uploads of the board went."""

    def last_upload(self) -> UploadRun | None:
        """The last upload, finished or not; None if none is remembered."""


class WakeRepository(Protocol):
    """Keeps one wake-up record per boot of the board."""

    def save(self, records: list[WakeRecord], received: str) -> int | None:
        """Keeps `records`, which arrived at `received`.

        Returns the highest sequence number now safe, None without any record: the board drops its own copies up to it.
        """


class SaveBoardStatus:
    """Keeps a status sent by the board without losing what the previous ones said."""

    def __init__(
        self, wakes: WakeRepository, boots: BoardJournal, memory: BoardJournal, last_status: BoardStatusRepository
    ) -> None:
        self._wakes = wakes
        self._boots = boots
        self._memory = memory
        self._last_status = last_status

    def execute(self, message: StatusBlock, now: float) -> int | None:
        """Keeps `message`, which arrives at `now`; returns the wake-up records to acknowledge to the board."""
        status = BoardStatus.arriving(message, now)
        acknowledged = self._wakes.save(WakeRecord.sent_in(message), status.reception_date)
        if status.starts_new_boot(previous=self._last_status.read()):
            self._boots.add(status)
        if status.reports_memory:
            self._memory.add(status)
        # Last: a new boot is recognised by comparing with the status kept before this one.
        self._last_status.save(status)
        return acknowledged


class ShowBoardStatus:
    """Gives the last status of the board and its last upload."""

    def __init__(self, last_status: BoardStatusRepository, uploads: UploadHistory) -> None:
        self._last_status = last_status
        self._uploads = uploads

    def execute(self) -> tuple[BoardStatus | None, UploadRun | None]:
        """The last status and the last upload, None for what the board never sent."""
        return self._last_status.read(), self._uploads.last_upload()
