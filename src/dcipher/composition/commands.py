"""The commands of the NAS: `dash`, `ingest`, `redecode`, `screenlog`."""

import argparse
from pathlib import Path

from .. import __version__
from ..cli_error import CliError
from ..default_paths import DEFAULT_DEFS, DEFAULT_OUT
from ..domain.recording import TripEvent
from ..domain.screen_journal import screen_journal
from ..domain.signals.definitions import Definitions
from ..infrastructure.board.settings import BoardConfigFile
from ..infrastructure.definitions import read_definitions
from ..infrastructure.sessions.recording import FrameRecorder, SessionDb, read_raw_log, utc_iso
from ..infrastructure.tripformat import TripFormatError, TripReader
from ..web.http.messages import parse_networks
from .dashboard_app import STATIC_DIR, dashboard_access, dashboard_server
from .reception_app import ReceptionStorage, board_access, preparing_thread, reception_server

SUFFIX = ".redecode.sqlite"


def redecode(defs: Definitions, raw: Path, out: Path | None = None, *, overwrite: bool = False) -> Path:
    """Decodes a session again from its raw log, with the current definitions.

    Writes the new session in `out`, next to the raw log by default; returns its path.
    """
    frames = list(read_raw_log(raw))
    if not frames:
        raise CliError(f"no readable frame in {raw}")
    target = out or raw.with_suffix(SUFFIX)
    if overwrite:
        _remove_redecoded(target)
    first, last = frames[0], frames[-1]
    db = SessionDb(
        target,
        defs,
        iface=first.iface,
        mode="redecode",
        raw_file=raw.name,
        tool_version=__version__,
        started_utc=utc_iso(first.ts),
    )
    recorder = FrameRecorder(defs, None, db, first.iface)
    for frame in frames:
        recorder.handle(frame)
    db.close(ended_utc=utc_iso(last.ts))
    recorder.print_counts()
    return target


def _remove_redecoded(target: Path) -> None:
    if not target.name.endswith(SUFFIX):
        raise CliError(f"--overwrite only replaces a .redecode.sqlite file, not {target.name}")
    for suffix in ("", "-wal", "-shm"):
        target.with_name(target.name + suffix).unlink(missing_ok=True)


MIN_TOKEN_LENGTH = 32


def read_token(path: Path) -> str:
    """The token held in `path`, refused if shorter than MIN_TOKEN_LENGTH characters."""
    token = path.read_text(encoding="utf-8").strip()
    if len(token) < MIN_TOKEN_LENGTH:
        raise CliError(f"token in {path} too short ({MIN_TOKEN_LENGTH} characters at least)")
    return token


def cmd_ingest(args: argparse.Namespace) -> int:
    """`dcipher ingest`: the NAS reception service."""
    board_token = read_token(args.token_file)
    access = board_access(board_token, parse_networks(args.allow_from))
    storage = ReceptionStorage(args.root, read_definitions(args.defs))
    settings = BoardConfigFile(args.board_config, board_token.encode())
    server = reception_server((args.host, args.port), access, storage, settings)
    print(f"trip reception on http://{args.host}:{server.server_address[1]}/ → {args.root}", flush=True)
    preparing = preparing_thread(storage)
    preparing.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        preparing.stop()
        server.server_close()
    return 0


def _add_reception(sub: argparse._SubParsersAction) -> None:
    """Adds `ingest` to the `dcipher` command."""
    g = sub.add_parser("ingest", help="receive the board's archive (no path to the bus)")
    g.add_argument("--root", type=Path, required=True, help="folder holding archive/, bus/, sessions/, status/")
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


def cmd_redecode(args: argparse.Namespace) -> int:
    """`dcipher redecode`: a session decoded again from its raw log with the current definitions."""
    out = redecode(read_definitions(args.defs), args.raw, args.out, overwrite=args.overwrite)
    print(f"decoded: {out}")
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


def _add_viewing(sub: argparse._SubParsersAction) -> None:
    """Adds `dash`, `redecode` and `screenlog` to the `dcipher` command."""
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

    d = sub.add_parser("redecode", help="rebuild the decoded layer from a raw capture")
    d.add_argument("raw", type=Path)
    d.add_argument("--defs", type=Path, default=DEFAULT_DEFS)
    d.add_argument("--out", type=Path, default=None)
    d.add_argument("--overwrite", action="store_true", help="replace an existing .redecode.sqlite")
    d.set_defaults(func=cmd_redecode)

    s = sub.add_parser("screenlog", help="what the head unit did during a recording of the board (.bin)")
    s.add_argument("recording", type=Path)
    s.set_defaults(func=cmd_screenlog)


def add_commands(sub: argparse._SubParsersAction) -> None:
    """Adds the commands of the NAS to the `dcipher` command."""
    _add_reception(sub)
    _add_viewing(sub)
