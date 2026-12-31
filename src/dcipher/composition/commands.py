"""The commands of the NAS: `dash`, `ingest`, `build`, `candump`, `screenlog`."""

import argparse
import logging
import sys
from pathlib import Path

from ..cli_error import CliError
from ..default_paths import DEFAULT_DEFS, DEFAULT_OUT
from ..domain.recording import TripEvent
from ..domain.screen_journal import screen_journal
from ..infrastructure.board.settings import BoardConfigFile
from ..infrastructure.candump import write_log
from ..infrastructure.definitions import read_definitions
from ..infrastructure.library import TripFolder
from ..infrastructure.tripformat import TripFormatError, TripReader
from ..web.http.messages import parse_networks
from .dashboard_app import STATIC_DIR, dashboard_access, dashboard_server
from .reception_app import ReceptionStorage, board_access, reception_server
from .recorded_trips import make_overview, trip_folder, trip_maker

type Subparsers = argparse._SubParsersAction[argparse.ArgumentParser]

MIN_TOKEN_LENGTH = 32


def read_token(path: Path) -> str:
    """The token held in `path`, refused if shorter than MIN_TOKEN_LENGTH characters."""
    token = path.read_text(encoding="utf-8").strip()
    if len(token) < MIN_TOKEN_LENGTH:
        raise CliError(f"token in {path} too short ({MIN_TOKEN_LENGTH} characters at least)")
    return token


def _log_to_output() -> None:
    logging.basicConfig(
        format="%(asctime)s %(levelname)s %(name)s: %(message)s", level=logging.INFO, stream=sys.stdout, force=True
    )


def cmd_ingest(args: argparse.Namespace) -> int:
    """`dcipher ingest`: the NAS reception service."""
    _log_to_output()
    board_token = read_token(args.token_file)
    access = board_access(board_token, parse_networks(args.allow_from))
    storage = ReceptionStorage(args.root, read_definitions(args.defs))
    settings = BoardConfigFile(args.board_config, board_token.encode())
    server = reception_server((args.host, args.port), access, storage, settings)
    print(f"trip reception on http://{args.host}:{server.server_address[1]}/ → {args.root}", flush=True)
    storage.trips.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        storage.trips.stop()
    return 0


def _add_reception(sub: Subparsers) -> None:
    """Adds `ingest` to the `dcipher` command."""
    g = sub.add_parser("ingest", help="receive the board's archive (no path to the bus)")
    g.add_argument("--root", type=Path, required=True, help="folder holding archive/, cuts/, sessions/, status/")
    g.add_argument("--token-file", type=Path, required=True, help="the board's token")
    g.add_argument(
        "--allow-from",
        action="append",
        default=[],
        help="client network or address accepted (repeatable; none: every client)",
    )
    g.add_argument("--host", default="127.0.0.1")
    g.add_argument("--port", type=int, default=8766)
    g.add_argument("--defs", type=Path, default=DEFAULT_DEFS)
    g.add_argument(
        "--board-config",
        type=Path,
        help="board settings served at /api/config (board.env format, read again when it changes); none: 404",
    )
    g.set_defaults(func=cmd_ingest)


def cmd_build(args: argparse.Namespace) -> int:
    """`dcipher build`: makes the files of the trips recorded by the laptop, or made by other definitions."""
    definitions = read_definitions(args.defs)
    library = trip_folder(args.out, definitions)
    maker = trip_maker(library, definitions)
    for trip_id in library.to_make():
        trip = maker.make(trip_id, library.recording(trip_id))
        print(f"{trip_id}: {trip.count} samples, {len(trip.events)} events")
    make_overview(library)
    return 0


def cmd_candump(args: argparse.Namespace) -> int:
    """`dcipher candump`: a recording of the board as text, which the CAN tools of Linux read."""
    path: Path = args.recording
    if not path.is_file():
        raise CliError(f"no recording {path}")
    try:
        write_log(sys.stdout, TripFolder(path.parent, "").recording(path.stem).records, "can0")
    except (TripFormatError, ValueError) as error:
        raise CliError(f"{path}: {error}") from error
    return 0


def cmd_screenlog(args: argparse.Namespace) -> int:
    """`dcipher screenlog`: what the head unit did during a recording, a line each, dated from its start."""
    try:
        events = (record for record in TripReader(args.recording) if isinstance(record, TripEvent))
        for note in screen_journal(events):
            print(f"{note.ms / 1000:10.3f} {'*' if note.by_board else ' '} {note.text}")
    except TripFormatError as error:
        raise CliError(f"{args.recording}: {error}") from error
    return 0


def cmd_dash(args: argparse.Namespace) -> int:
    """`dcipher dash`: the dashboard web server."""
    _log_to_output()
    if not (STATIC_DIR / "index.html").is_file():
        raise CliError(f"interface files missing from {STATIC_DIR}")
    access = dashboard_access(args.host, tuple(args.allowed_host), parse_networks(args.allow_from))
    definitions = read_definitions(args.defs)
    server = dashboard_server((args.host, args.port), access, args.out, definitions, args.board_status)
    print(f"dashboard: http://{args.host}:{server.server_address[1]}/ (read-only, Ctrl-C to stop)")
    print(f"sessions: {args.out}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()
    return 0


def _add_viewing(sub: Subparsers) -> None:
    """Adds `dash`, `build`, `candump` and `screenlog` to the `dcipher` command."""
    b = sub.add_parser("dash", help="local dashboard: recorded trips, replay, stats (read-only)")
    b.add_argument("--out", type=Path, default=DEFAULT_OUT, help="sessions folder")
    b.add_argument("--defs", type=Path, default=DEFAULT_DEFS)
    b.add_argument("--host", default="127.0.0.1")
    b.add_argument("--port", type=int, default=8765)
    b.add_argument("--allowed-host", action="append", default=[], help="name accepted in the Host header (repeatable)")
    b.add_argument(
        "--allow-from",
        action="append",
        default=[],
        help="client network or address accepted (repeatable; none: every client)",
    )
    b.add_argument("--board-status", type=Path, help="NAS only: show the board state from this device.json")
    b.set_defaults(func=cmd_dash)

    d = sub.add_parser("build", help="make the trip files that are missing or out of date")
    d.add_argument("--out", type=Path, default=DEFAULT_OUT, help="sessions folder")
    d.add_argument("--defs", type=Path, default=DEFAULT_DEFS)
    d.set_defaults(func=cmd_build)

    c = sub.add_parser("candump", help="print a trip of the board (.bin) in the text format of candump")
    c.add_argument("recording", type=Path)
    c.set_defaults(func=cmd_candump)

    s = sub.add_parser("screenlog", help="what the head unit did during a recording of the board (.bin)")
    s.add_argument("recording", type=Path)
    s.set_defaults(func=cmd_screenlog)


def add_commands(sub: Subparsers) -> None:
    """Adds the commands of the NAS to the `dcipher` command."""
    _add_reception(sub)
    _add_viewing(sub)
