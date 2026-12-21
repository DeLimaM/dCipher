"""Section "Archive" of the board's details."""

from ....domain.board.board_alert import BoardAlert
from ....domain.board.board_state import BoardState
from ....domain.board.board_status import BoardStatus
from ....domain.board.upload_run import UploadRun
from .delay_text import DelayText
from .fact import Fact

SECTION = "Archive"
SECTOR_KIB = 4
LAST_UPLOAD = "Last upload"
STORAGES = {"sd": "SD card", "flash": "internal flash", "none": "none"}
LOSSES = {
    BoardAlert.WRITE_ERRORS: "Write errors",
    BoardAlert.OVERWRITTEN: "Overwritten before upload",
    BoardAlert.RECORDS_LOST: "Records lost",
}


class ArchiveFacts:
    """The recording kept by the board: where it is, what is left to send, what was lost."""

    def __init__(self, status: BoardStatus, upload: UploadRun | None, now: float) -> None:
        self._status = status
        self._archive = status.archive
        self._upload = upload
        self._now = now

    @staticmethod
    def megabytes(sectors: int) -> str:
        """A number of archive sectors in MB."""
        return f"{sectors * SECTOR_KIB / 1024:.1f}"

    def facts(self) -> list[Fact]:
        """The lines of the section."""
        return [
            *(self._storage_facts() if self._archive else []),
            Fact(SECTION, "Waiting for the NAS", f"{self.megabytes(self._status.unsent_sectors)} MB"),
            *self._upload_facts(),
            *self._loss_facts(),
        ]

    def _storage_facts(self) -> list[Fact]:
        failed = BoardAlert.ARCHIVE_FAILED.count_in(self._status.content) > 0
        facts = [Fact(SECTION, "Storage", self._storage_text(), alert=failed)]
        size = self._archive.count("card_mb")
        if self._archive.get("store") == "sd" and size:
            facts.append(Fact(SECTION, "Card size", f"{size / 1024:.1f} GB"))
        return facts

    def _storage_text(self) -> str:
        storage = str(self._archive.get("store", "–"))
        text = STORAGES.get(storage, storage)
        card = self._archive.get("sd")
        if storage != "sd" and card not in (None, "none"):  # fallback to the internal memory: say why
            text += f" (SD card {card})"
        state = self._archive.get("state")
        if state not in (None, "ready"):
            text += f", {state}"
        return text

    def _upload_facts(self) -> list[Fact]:
        if self._status.state(self._now) is BoardState.UPLOADING:
            return [Fact(SECTION, LAST_UPLOAD, "in progress")]
        upload = self._upload
        if upload is None:
            return []
        sent = f"{self.megabytes(upload.sent_sectors)} MB in {DelayText.lasting(upload.ended - upload.started)}"
        left = f"{self.megabytes(upload.left_sectors)} MB left" if upload.left_sectors else "all sent"
        network = f" ({upload.network})" if upload.network else ""
        return [Fact(SECTION, LAST_UPLOAD, "{at:day}", tip=f"{sent}, {left}{network}", times={"at": upload.ended})]

    def _loss_facts(self) -> list[Fact]:
        counts = {label: loss.count_in(self._status.content) for loss, label in LOSSES.items()}
        return [Fact(SECTION, label, f"{count:,}", alert=count > 0) for label, count in counts.items()]
