"""Trip reception command (NAS)."""

from __future__ import annotations

import argparse
from pathlib import Path

from ..core.boardconfig import BoardConfigFile
from ..core.cli_support import DEFAULT_DEFS, CliError
from ..core.definitions import load
from ..core.tripstore import TRIPS_FROM, TRIPS_FROM_CAPTURES, TripStore
from .ingest import make_ingest_server


def cmd_ingest(args: argparse.Namespace) -> int:
    token = args.token_file.read_text(encoding="utf-8").strip()
    if len(token) < 32:
        raise CliError(f"token in {args.token_file} too short (32 characters at least)")
    store = TripStore(args.root, load(args.defs), trips_from=args.trips_from)
    server = make_ingest_server(store, token, args.host, args.port, BoardConfigFile(args.board_config, token.encode()))
    print(f"trip reception on http://{args.host}:{server.server_address[1]}/ → {args.root}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def add_commands(sub: argparse._SubParsersAction) -> None:
    g = sub.add_parser("ingest", help="receive trips uploaded by the board (no path to the bus)")
    g.add_argument("--root", type=Path, required=True, help="folder holding sessions/, rejected/, index/, status/")
    g.add_argument("--token-file", type=Path, required=True)
    g.add_argument("--host", default="127.0.0.1")
    g.add_argument("--port", type=int, default=8766)
    g.add_argument("--defs", type=Path, default=DEFAULT_DEFS)
    g.add_argument(
        "--board-config",
        type=Path,
        help="board settings served at /api/config (board.env format, read again when it changes); none: 404",
    )
    g.add_argument(
        "--trips-from",
        choices=TRIPS_FROM,
        default=TRIPS_FROM_CAPTURES,
        help="cut trips from the board's filtered captures or from the whole-bus archive (the other is only kept)",
    )
    g.set_defaults(func=cmd_ingest)
