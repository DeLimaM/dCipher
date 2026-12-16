"""The reception service (NAS)."""

from collections.abc import Callable
from functools import partial

from ..application.board.save_board_status import SaveBoardStatus
from ..application.reception.receive_archive import ReceiveArchive
from ..domain.boardtables.dashboard_table import DashboardTable
from ..domain.boardtables.live_table_error import LiveTableError
from ..domain.boardtables.poll_plan import PollPlan
from ..domain.boardtables.poll_plan_error import PollPlanError
from ..infrastructure.background.cutting_thread import CuttingThread
from ..infrastructure.background.preparing_thread import PreparingThread
from ..infrastructure.board.board_config_file import BoardConfigFile
from ..infrastructure.board.boot_journal import BootJournal
from ..infrastructure.board.device_status_file import DeviceStatusFile
from ..infrastructure.board.firmware_file import FirmwareFile
from ..infrastructure.board.heap_journal import HeapJournal
from ..infrastructure.board.wake_journal import WakeJournal
from ..web.http.access import Access, Network
from ..web.http.route import Route
from ..web.reception.archive_controller import ArchiveController
from ..web.reception.board_config_controller import BoardConfigController
from ..web.reception.device_controller import DeviceController
from ..web.reception.firmware_controller import FirmwareController
from ..web.reception.health_controller import HealthController
from ..web.reception.ingest_server import IngestServer
from ..web.reception.table_controller import TableController
from .reception_storage import ReceptionStorage
from .trip_actions import TripActions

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
