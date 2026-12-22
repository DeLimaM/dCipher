"""The reception service (NAS)."""

from collections.abc import Callable
from functools import partial
from pathlib import Path

from ..application.board import save_board_status
from ..application.reception import CutArchive, free_name, publish_trip
from ..domain.boardtables.live_table import dashboard_table
from ..domain.boardtables.poll_plan import PollPlan, PollPlanError
from ..domain.boardtables.rpn import LiveTableError
from ..domain.dating import Arrival, TripTime, date_trip
from ..domain.recording import Trip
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
from ..infrastructure.sessions.decoding import SessionFolder
from ..web import reception
from ..web.http.messages import Access, Network, Request, Response, Route
from .recorded_trips import RecordedTrips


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
        self._published = SessionFolder(self.sessions, defs)
        self.cutting = CutArchive(self._open_cutter)
        # A card of the archive without any cut capture yet is resumed too: its cutting may have been waiting.
        parents = [root / "bus", root / "archive"]
        self.cutting.resume({f.name for parent in parents if parent.is_dir() for f in parent.iterdir() if f.is_dir()})

    def _open_cutter(self, card: str) -> CaptureStore:
        folder = CaptureFolder(self.root / "bus" / card, self.root / "archive" / card)
        publish = partial(publish_trip, self._published, self.clock)
        trips = TripAssembler(folder, self.sessions, self.defs, self._name, publish)
        return CaptureStore(folder, trips, self._date)

    def _name(self, start: float) -> str:
        return free_name(start, self._published, self.cutting.open_trips())

    def _date(self, capture: Trip, arrival: Arrival) -> TripTime:
        return date_trip(capture, arrival, self.clock.read())


BOARD = "board"  # the scope of the board's token
FIRMWARE_IMAGE = "firmware/dcipher.bin"
PRINT = partial(print, flush=True)  # the service's log is read while it runs


def board_access(board_token: str, allow_from: tuple[Network, ...] = ()) -> Access:
    """The board's token opens the board's routes."""
    return Access(networks=allow_from, tokens={board_token: frozenset({BOARD})})


def reception_server(
    address: tuple[str, int],
    access: Access,
    storage: ReceptionStorage,
    settings: BoardConfigFile,
    log: Callable[[str], None] = PRINT,
) -> reception.IngestServer:
    """Receives the board's archive and status, and gives it what it needs to run.

    Only this service writes to the data folder. Every route but `/api/health` requires the board's token. Exact
    formats: `docs/protocols.md`. No path to the bus.
    """
    cutting = CuttingThread(storage.cutting, log)
    firmware = FirmwareFile(storage.root / FIRMWARE_IMAGE)
    save_status = partial(
        save_board_status,
        wakes=WakeJournal(storage.status / "wakes.jsonl"),
        boots=BootJournal(storage.status / "boots.jsonl"),
        memory=HeapJournal(storage.status / "heap.jsonl"),
        last_status=DeviceStatusFile(storage.status / "device.json"),
    )
    routes = [
        Route("GET", "/api/health", partial(reception.get_health, storage.clock)),
        Route("GET", "/api/poll", _poll_route(storage.defs, log), BOARD),
        Route("GET", "/api/decode", _decode_route(storage.defs, log), BOARD),
        Route("GET", "/api/config", partial(reception.get_board_config, settings), BOARD),
        Route("PUT", "/api/archive", partial(reception.put_archive, storage.archive, cutting, log), BOARD),
        Route("POST", "/api/device", partial(reception.post_status, save_status), BOARD),
        Route("GET", "/api/firmware", partial(reception.get_firmware_manifest, firmware), BOARD),
        Route("GET", "/api/firmware/image", partial(reception.get_firmware_image, firmware), BOARD),
    ]
    return reception.IngestServer(address, routes, access, cutting, log)


def preparing_thread(storage: ReceptionStorage, log: Callable[[str], None] = PRINT) -> PreparingThread:
    """What computes the dashboard's answers ahead."""
    return PreparingThread(RecordedTrips(storage.sessions, storage.defs).prepare, log)


def _poll_route(defs: Definitions, log: Callable[[str], None]) -> Callable[[Request], Response]:
    try:
        return partial(reception.get_table, PollPlan.of(defs), "")
    except PollPlanError as error:
        log(f"ingest: polling list refused, the board keeps its own: {error}")
        return partial(reception.get_table, None, str(error))


def _decode_route(defs: Definitions, log: Callable[[str], None]) -> Callable[[Request], Response]:
    try:
        return partial(reception.get_table, dashboard_table(defs), "")
    except LiveTableError as error:
        log(f"ingest: decoding table refused, the board keeps its own: {error}")
        return partial(reception.get_table, None, str(error))
