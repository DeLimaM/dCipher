"""The reception service (NAS)."""

from collections.abc import Callable
from functools import partial
from pathlib import Path

from ..application.board import SaveBoardStatus
from ..application.reception import CutArchive, DateCapture, NameTrip, PublishTrip, ReceiveArchive
from ..domain.boardtables.live_table import DashboardTable
from ..domain.boardtables.poll_plan import PollPlan, PollPlanError
from ..domain.boardtables.rpn import LiveTableError
from ..domain.signals.definitions import Definitions
from ..infrastructure.archive import ArchiveStore
from ..infrastructure.background import CuttingThread, PreparingThread
from ..infrastructure.board.firmware import FirmwareFile
from ..infrastructure.board.journals import (
    BootJournal,
    ClockCalibrationFile,
    DeviceStatusFile,
    HeapJournal,
    WakeJournal,
)
from ..infrastructure.board.settings import BoardConfigFile
from ..infrastructure.captures.assembly import TripAssembler
from ..infrastructure.captures.capture_store import CaptureStore
from ..infrastructure.captures.folder import CaptureFolder
from ..infrastructure.sessions.decoding import SessionFolder, TripDecoder
from ..web.http.messages import Access, Network, Route
from ..web.reception import (
    ArchiveController,
    BoardConfigController,
    DeviceController,
    FirmwareController,
    HealthController,
    IngestServer,
    TableController,
)
from .trip_actions import TripActions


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


BOARD = "board"  # the scope of the board's token
FIRMWARE_IMAGE = "firmware/dcipher.bin"
PRINT = partial(print, flush=True)  # the service's log is read while it runs


class ReceptionApp:
    """Receives the board's archive and status, and gives it what it needs to run.

    Only this service writes to the data folder. Every route but `/api/health` requires the board's token. Exact
    formats: `docs/protocols.md`. No path to the bus.
    """

    def __init__(
        self,
        storage: ReceptionStorage,
        settings: BoardConfigFile,
        log: Callable[[str], None] = PRINT,
    ) -> None:
        self._storage = storage
        self._settings = settings
        self._log = log

    @staticmethod
    def access(board_token: str, allow_from: tuple[Network, ...] = ()) -> Access:
        """The board's token opens the board's routes."""
        return Access(networks=allow_from, tokens={board_token: frozenset({BOARD})})

    def server(self, address: tuple[str, int], access: Access) -> IngestServer:
        """The service on `address`."""
        cutting = CuttingThread(self._storage.cutting, self._log)
        return IngestServer(address, self._routes(cutting), access, cutting, self._log)

    def preparing(self) -> PreparingThread:
        """What computes the dashboard's answers ahead."""
        return PreparingThread(TripActions(self._storage.sessions, self._storage.defs).prepare, self._log)

    def _routes(self, cutting: CuttingThread) -> list[Route]:
        firmware = FirmwareController(FirmwareFile(self._storage.root / FIRMWARE_IMAGE))
        archive = ArchiveController(ReceiveArchive(self._storage.archive, cutting), self._log)
        return [
            Route("GET", "/api/health", HealthController(self._storage.clock).get),
            Route("GET", "/api/poll", self._poll().get, BOARD),
            Route("GET", "/api/decode", self._decode().get, BOARD),
            Route("GET", "/api/config", BoardConfigController(self._settings).get, BOARD),
            Route("PUT", "/api/archive", archive.put, BOARD),
            Route("POST", "/api/device", self._device().post, BOARD),
            Route("GET", "/api/firmware", firmware.manifest, BOARD),
            Route("GET", "/api/firmware/image", firmware.image, BOARD),
        ]

    def _device(self) -> DeviceController:
        status = self._storage.status
        return DeviceController(
            SaveBoardStatus(
                wakes=WakeJournal(status / "wakes.jsonl"),
                boots=BootJournal(status / "boots.jsonl"),
                memory=HeapJournal(status / "heap.jsonl"),
                last_status=DeviceStatusFile(status / "device.json"),
            )
        )

    def _poll(self) -> TableController:
        try:
            return TableController(PollPlan.of(self._storage.defs), "")
        except PollPlanError as error:
            self._log(f"ingest: polling list refused, the board keeps its own: {error}")
            return TableController(None, str(error))

    def _decode(self) -> TableController:
        try:
            return TableController(DashboardTable(self._storage.defs).table(), "")
        except LiveTableError as error:
            self._log(f"ingest: decoding table refused, the board keeps its own: {error}")
            return TableController(None, str(error))
