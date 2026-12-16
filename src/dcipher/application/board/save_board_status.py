"""Action: keep the status the board just sent."""

from ...domain.board.board_status import BoardStatus
from ...domain.board.status_block import StatusBlock
from ...domain.board.wake_record import WakeRecord
from ..ports.board_journal import BoardJournal
from ..ports.board_status_repository import BoardStatusRepository
from ..ports.wake_repository import WakeRepository


class SaveBoardStatus:
    """Keeps a status sent by the board, and what the next status would otherwise erase."""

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
