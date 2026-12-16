"""Action: keep a chunk of the board's archive."""

from ...domain.dating.arrival import Arrival
from ..ports.archive_repository import ArchiveRepository
from ..ports.archive_result import ArchiveResult
from ..ports.cutting_queue import CuttingQueue


class ReceiveArchive:
    """Keeps a chunk, and has it cut into trips afterwards: the board does not wait for the cutting."""

    def __init__(self, archive: ArchiveRepository, cutting: CuttingQueue) -> None:
        self._archive = archive
        self._cutting = cutting

    def execute(self, card: str, first: int, body: bytes, arrival: Arrival) -> ArchiveResult:
        """What to acknowledge to the board."""
        result = self._archive.receive(card, first, body)
        self._cutting.cut(card, result.written, arrival)
        return result
