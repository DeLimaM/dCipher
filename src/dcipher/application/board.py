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
    """Keeps the outcome of the board's uploads."""

    def last_upload(self) -> UploadRun | None:
        """The last upload, finished or not; None if none is remembered."""


class WakeRepository(Protocol):
    """Keeps one wake-up record per boot of the board."""

    def save(self, records: list[WakeRecord], received: str) -> int | None:
        """Keeps `records`, which arrived at `received`.

        Returns the highest sequence number now safe, None without any record: the board drops its own copies up to it.
        """


def save_board_status(
    message: StatusBlock,
    now: float,
    *,
    wakes: WakeRepository,
    boots: BoardJournal,
    memory: BoardJournal,
    last_status: BoardStatusRepository,
) -> int | None:
    """Keeps a status that arrives at `now`, without losing the fields that only the previous ones had.

    Returns the wake-up records to acknowledge to the board.
    """
    status = BoardStatus.arriving(message, now)
    acknowledged = wakes.save(WakeRecord.sent_in(message), status.reception_date)
    if status.starts_new_boot(previous=last_status.read()):
        boots.add(status)
    if status.reports_memory:
        memory.add(status)
    # Last: a new boot is recognised by comparing with the status kept before this one.
    last_status.save(status)
    return acknowledged
