"""The dashboard service."""

from functools import partial
from pathlib import Path

from ..domain.signals.definitions import Definitions
from ..infrastructure.board.journals import DeviceStatusFile, HeapJournal
from ..infrastructure.files import FolderFiles
from ..web.dashboard.answers import TripAnswers
from ..web.dashboard.board_page import get_board
from ..web.dashboard.routes import TripRoutes, get_health, static_routes
from ..web.http.cache import ResponseCache
from ..web.http.messages import Access, Network, Route
from ..web.http.server import HttpService
from .recorded_trips import trip_folder

STATIC_DIR = Path(__file__).resolve().parents[1] / "web/dashboard/static"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


def dashboard_access(host: str, extra_hosts: tuple[str, ...], allow_from: tuple[Network, ...]) -> Access:
    """Who may open the dashboard served on `host`.

    `Host` header filter: local names when listening locally, plus `extra_hosts`; on another address, only if names are
    given. `allow_from`: client networks accepted (empty: all).
    """
    names = set(LOCAL_HOSTS) if host in LOCAL_HOSTS else set()
    if extra_hosts:
        names |= {host, *extra_hosts}
    return Access(networks=allow_from, hosts=frozenset(names))


def dashboard_server(
    address: tuple[str, int],
    access: Access,
    sessions: Path,
    defs: Definitions,
    board_status: Path | None = None,
    *,
    static: Path = STATIC_DIR,
) -> HttpService:
    """Shows the recorded trips of one folder, and the state of the board if `board_status` is given. Read-only."""
    library, memory = trip_folder(sessions, defs), ResponseCache()
    trips = TripRoutes(library, TripAnswers(library, defs, memory), defs.version)
    routes = [*static_routes(FolderFiles(static), memory), Route("GET", "/api/health", get_health), *trips.routes()]
    if board_status is not None:
        uploads = HeapJournal(board_status.with_name("heap.jsonl"))
        routes.append(Route("GET", "/api/board", partial(get_board, DeviceStatusFile(board_status), uploads)))
    return HttpService("dash", address, routes, access)
