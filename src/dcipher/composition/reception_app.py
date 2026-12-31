"""The reception service (NAS)."""

import logging
from collections.abc import Callable
from functools import partial
from pathlib import Path

from ..application.board import save_board_status
from ..application.trips import ArchiveToTrips
from ..domain.boardtables.live_table import dashboard_table
from ..domain.boardtables.poll_plan import PollPlan, PollPlanError
from ..domain.boardtables.rpn import LiveTableError
from ..domain.signals.definitions import Definitions
from ..infrastructure.archive import ArchiveStore
from ..infrastructure.background import BackgroundTrips
from ..infrastructure.board.firmware import FirmwareFile
from ..infrastructure.board.journals import (
    BootJournal,
    ClockCalibrationFile,
    DeviceStatusFile,
    HeapJournal,
    WakeJournal,
)
from ..infrastructure.board.settings import BoardConfigFile
from ..infrastructure.ledger import CutLedgerFolder
from ..web import reception
from ..web.http.messages import Access, Network, Request, Response, Route
from ..web.http.server import HttpService
from .recorded_trips import make_overview, trip_folder, trip_maker

log = logging.getLogger("ingest")


class ReceptionStorage:
    """Everything the reception service receives, and the trips it makes.

    The archive (`archive/<card>/`) is the reference: the trips (`sessions/`) are drawn from it, and `cuts/` holds where
    the cutting stands. What the board says of itself goes to `status/`.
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
        library = trip_folder(self.sessions, defs)
        maker = trip_maker(library, defs)
        cutting = ArchiveToTrips(self.archive, CutLedgerFolder(root / "cuts"), self.clock, library, maker)
        overview = partial(make_overview, library)
        self.trips = BackgroundTrips(self.archive.cards(), cutting, library, maker, overview)


BOARD = "board"  # the scope of the board's token
FIRMWARE_IMAGE = "firmware/dcipher.bin"


def board_access(board_token: str, allow_from: tuple[Network, ...] = ()) -> Access:
    """The board's token opens the board's routes."""
    return Access(networks=allow_from, tokens={board_token: frozenset({BOARD})})


def reception_server(
    address: tuple[str, int], access: Access, storage: ReceptionStorage, settings: BoardConfigFile
) -> HttpService:
    """Receives the board's archive and status, and gives it what it needs to run.

    Only this service writes to the data folder. Every route but `/api/health` requires the board's token. Exact
    formats: `docs/protocols.md`. No path to the bus.
    """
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
        Route("GET", "/api/poll", _poll_route(storage.defs), BOARD),
        Route("GET", "/api/decode", _decode_route(storage.defs), BOARD),
        Route("GET", "/api/config", partial(reception.get_board_config, settings), BOARD),
        Route("PUT", "/api/archive", partial(reception.put_archive, storage.archive, storage.trips), BOARD),
        Route("POST", "/api/device", partial(reception.post_status, save_status, storage.trips), BOARD),
        Route("GET", "/api/firmware", partial(reception.get_firmware_manifest, firmware), BOARD),
        Route("GET", "/api/firmware/image", partial(reception.get_firmware_image, firmware), BOARD),
    ]
    return HttpService("ingest", address, routes, access)


def _poll_route(defs: Definitions) -> Callable[[Request], Response]:
    try:
        return partial(reception.get_table, PollPlan.of(defs), "")
    except PollPlanError as error:
        log.error("polling list refused, the board keeps its own: %s", error)
        return partial(reception.get_table, None, str(error))


def _decode_route(defs: Definitions) -> Callable[[Request], Response]:
    try:
        return partial(reception.get_table, dashboard_table(defs), "")
    except LiveTableError as error:
        log.error("decoding table refused, the board keeps its own: %s", error)
        return partial(reception.get_table, None, str(error))
