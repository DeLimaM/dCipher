"""The NAS data folder, as the reception service writes it."""

from pathlib import Path

from ..application.reception.cut_archive import CutArchive
from ..application.reception.date_capture import DateCapture
from ..application.reception.name_trip import NameTrip
from ..application.reception.publish_trip import PublishTrip
from ..domain.signals.definitions import Definitions
from ..infrastructure.archive.archive_store import ArchiveStore
from ..infrastructure.board.clock_calibration_file import ClockCalibrationFile
from ..infrastructure.captures.capture_folder import CaptureFolder
from ..infrastructure.captures.capture_store import CaptureStore
from ..infrastructure.captures.trip_assembler import TripAssembler
from ..infrastructure.sessions.session_folder import SessionFolder
from ..infrastructure.sessions.trip_decoder import TripDecoder


class ReceptionStorage:
    """Everything the reception service receives, and the trips it publishes.

    The archive (`archive/<card>/`) is cut into trips under `bus/<card>/`; trips are published in `sessions/`; what the
    board says of itself goes to `status/`. Receiving a chunk (`archive`) and cutting it (`cutting`) are separate steps:
    the service acknowledges the board in between.
    """

    def __init__(self, root: Path, defs: Definitions) -> None:
        self.root = root
        self.defs = defs
        self.sessions = root / "sessions"
        self.status = root / "status"
        for folder in (self.sessions, self.status):
            folder.mkdir(parents=True, exist_ok=True)
        self.archive = ArchiveStore(root / "archive")
        self.clock = ClockCalibrationFile(self.status / "clock.json")
        self._published = SessionFolder(self.sessions, TripDecoder(defs))
        self.cutting = CutArchive(self._open_cutter)
        # A card of the archive without any cut capture yet is resumed too: its cutting may have been waiting.
        parents = [root / "bus", root / "archive"]
        self.cutting.resume({f.name for parent in parents if parent.is_dir() for f in parent.iterdir() if f.is_dir()})

    def _open_cutter(self, card: str) -> CaptureStore:
        folder = CaptureFolder(self.root / "bus" / card, self.root / "archive" / card)
        name = NameTrip(self._published, self.cutting.open_trips)
        publish = PublishTrip(self._published, self.clock)
        trips = TripAssembler(folder, self.sessions, self.defs, name.execute, publish.execute)
        return CaptureStore(folder, trips, DateCapture(self.clock).execute)
