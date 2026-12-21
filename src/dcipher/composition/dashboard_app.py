"""The dashboard service."""

from collections.abc import Callable
from functools import partial
from pathlib import Path

from ..application.board.show_board_status import ShowBoardStatus
from ..domain.signals.definitions import Definitions
from ..infrastructure.board.device_status_file import DeviceStatusFile
from ..infrastructure.board.heap_journal import HeapJournal
from ..infrastructure.files.folder_files import FolderFiles
from ..web.dashboard.all_trips_controller import AllTripsController
from ..web.dashboard.board.board_controller import BoardController
from ..web.dashboard.board.board_presenter import BoardPresenter
from ..web.dashboard.health_controller import HealthController
from ..web.dashboard.static_controller import StaticController
from ..web.dashboard.trip_controller import TripController
from ..web.dashboard.trips_controller import TripsController
from ..web.dashboard.versioned_responses import VersionedResponses
from ..web.http.access import Access, Network
from ..web.http.http_service import HttpService
from ..web.http.response_cache import ResponseCache
from ..web.http.route import Route
from .trip_actions import TripActions

STATIC_DIR = Path(__file__).resolve().parents[1] / "web/dashboard/static"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
PRINT = partial(print, flush=True)  # the service's log is read while it runs


class DashboardApp:
    """Shows the recorded trips of one folder, and the state of the board if `board_status` is given. Read-only."""

    def __init__(
        self,
        sessions: Path,
        defs: Definitions | None,
        board_status: Path | None = None,
        static: Path = STATIC_DIR,
    ) -> None:
        self.actions = TripActions(sessions, defs)
        self._defs = defs
        self._board_status = board_status
        self._static = static

    @staticmethod
    def access(host: str, extra_hosts: tuple[str, ...], allow_from: tuple[Network, ...]) -> Access:
        """Who may open the dashboard served on `host`.

        `Host` header filter: local names when listening locally, plus `extra_hosts`; on another address, only if names
        are given. `allow_from`: client networks accepted (empty: all).
        """
        names = set(LOCAL_HOSTS) if host in LOCAL_HOSTS else set()
        if extra_hosts:
            names |= {host, *extra_hosts}
        return Access(networks=allow_from, hosts=frozenset(names))

    def server(self, address: tuple[str, int], access: Access, log: Callable[[str], None] = PRINT) -> HttpService:
        """The service on `address`; refusals go to `log`."""
        return HttpService("dash", address, self._routes(), access, log)

    def _routes(self) -> list[Route]:
        """The interface files, then the API."""
        actions, memory = self.actions, ResponseCache()
        responses = VersionedResponses(memory, actions.statuses)
        trips = TripsController(actions.list_trips, self._defs.version if self._defs else None)
        all_trips = AllTripsController(actions.list_trips, actions.answers, responses)
        trip = TripController(actions.list_trips, actions.answers, responses)
        return [
            *StaticController(FolderFiles(self._static), memory).routes(),
            Route("GET", "/api/health", HealthController().get),
            Route("GET", "/api/sessions", trips.get),
            Route("GET", "/api/overall", all_trips.get),
            *self._board_routes(),
            Route("GET", r"/api/session/([^/]+)/(data|stats|events)", trip.get),
        ]

    def _board_routes(self) -> list[Route]:
        if self._board_status is None:
            return []
        last_status = DeviceStatusFile(self._board_status)
        uploads = HeapJournal(self._board_status.with_name("heap.jsonl"))
        board = BoardController(ShowBoardStatus(last_status, uploads), BoardPresenter())
        return [Route("GET", "/api/board", board.get)]
