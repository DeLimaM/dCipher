"""Reception service command (NAS)."""

from __future__ import annotations

import argparse
import threading
from pathlib import Path

from ..core.boardconfig import BoardConfigFile
from ..core.cli_support import DEFAULT_DEFS, CliError
from ..core.definitions import load
from ..core.tripstore import TripStore
from ..core.web import networks
from ..viewer.sessions import SessionStore
from .ingest import make_ingest_server, prepare_forever, token_access

MIN_TOKEN_LENGTH = 32


def read_token(path: Path) -> str:
    """The token held in `path`, refused if shorter than MIN_TOKEN_LENGTH characters."""
    token = path.read_text(encoding="utf-8").strip()
    if len(token) < MIN_TOKEN_LENGTH:
        raise CliError(f"token in {path} too short ({MIN_TOKEN_LENGTH} characters at least)")
    return token


def cmd_ingest(args: argparse.Namespace) -> int:
    """`dcipher ingest`: the NAS reception service."""
    board_token, laptop_token = read_token(args.token_file), read_token(args.laptop_token_file)
    try:
        access = token_access(board_token, laptop_token, networks(args.allow_from))
    except ValueError as exc:
        raise CliError(str(exc)) from None
    defs = load(args.defs)
    store = TripStore(args.root, defs)
    config = BoardConfigFile(args.board_config, board_token.encode())
    server = make_ingest_server(store, access, args.host, args.port, config)
    print(f"trip reception on http://{args.host}:{server.server_address[1]}/ → {args.root}", flush=True)
    stop = threading.Event()
    preparing = threading.Thread(
        target=prepare_forever, args=(SessionStore(store.sessions, defs), stop), name="prepare", daemon=True
    )
    preparing.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        server.server_close()
    return 0


def add_commands(sub: argparse._SubParsersAction) -> None:
    """Adds `ingest` to the `dcipher` command."""
    g = sub.add_parser("ingest", help="receive the board's archive and the laptop's trips (no path to the bus)")
    g.add_argument("--root", type=Path, required=True, help="folder holding archive/, bus/, sessions/, status/")
    g.add_argument("--token-file", type=Path, required=True, help="the board's token")
    g.add_argument("--laptop-token-file", type=Path, required=True, help="the laptop's token (sync)")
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
