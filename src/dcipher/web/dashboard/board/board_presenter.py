"""Presenter of the board status page."""

from typing import Any

from ....domain.board.board_alert import BoardAlert
from ....domain.board.board_state import BoardState
from ....domain.board.board_status import BoardStatus
from ....domain.board.upload_run import UploadRun
from .archive_facts import ArchiveFacts
from .board_facts import BoardFacts
from .bus_facts import BusFacts
from .delay_text import DelayText
from .fact import Fact
from .firmware_facts import FirmwareFacts
from .link_facts import LinkFacts

ALERTS = {
    BoardAlert.ARCHIVE_FAILED: "archive failed",
    BoardAlert.WRITE_ERRORS: "archive write errors",
    BoardAlert.OVERWRITTEN: "unsent data overwritten",
    BoardAlert.RECORDS_LOST: "records lost",
    BoardAlert.BUS_OFF: "CAN bus-off",
    BoardAlert.FRAMES_DROPPED: "frames dropped",
}


class BoardPresenter:
    """Turns the board's status into what the page displays: a state, a sentence, details by section."""

    def present(self, status: BoardStatus | None, upload: UploadRun | None, now: float) -> dict[str, Any]:
        """The page at `now`; `status` is None as long as the board has not sent anything."""
        if status is None:
            return {"state": BoardState.NEVER, "label": "Board: no contact yet", "age": "", "facts": []}
        state = status.state(now)
        return {
            "state": state,
            "label": f"Board: {self._sentence(status, state)}",
            "age": DelayText.ago(status.age(now)),
            "facts": [fact.to_json() for fact in self._details(status, upload, now)],
        }

    def _sentence(self, status: BoardStatus, state: BoardState) -> str:
        if state is BoardState.UPLOADING:
            done, total = status.content.count("upload_done"), status.content.count("upload_total")
            progress = f" {ArchiveFacts.megabytes(done)} of {ArchiveFacts.megabytes(total)} MB" if total else ""
            return f"uploading{progress}"
        if status.alert is not None:
            return ALERTS[status.alert]
        if state is BoardState.WAITING:
            return f"{ArchiveFacts.megabytes(status.unsent_sectors)} MB waiting"
        return "all sent"

    @staticmethod
    def _details(status: BoardStatus, upload: UploadRun | None, now: float) -> list[Fact]:
        return [
            *LinkFacts(status, now).facts(),
            *ArchiveFacts(status, upload, now).facts(),
            *BusFacts(status).facts(),
            *BoardFacts(status).facts(),
            *FirmwareFacts(status).facts(),
        ]
