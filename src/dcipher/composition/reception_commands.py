"""The command of the reception service (NAS)."""

import argparse
from pathlib import Path

from ..cli_error import CliError
from ..default_paths import DEFAULT_DEFS
from ..infrastructure.board.board_config_file import BoardConfigFile
from ..infrastructure.definitions.definitions_file import DefinitionsFile
from ..web.http.access import Access
from .reception_app import ReceptionApp
from .reception_storage import ReceptionStorage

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
    access = ReceptionApp.access(board_token, Access.parse_networks(args.allow_from))
    storage = ReceptionStorage(args.root, DefinitionsFile(args.defs).read())
    app = ReceptionApp(storage, BoardConfigFile(args.board_config, board_token.encode()))
    server = app.server((args.host, args.port), access)
    print(f"trip reception on http://{args.host}:{server.server_address[1]}/ → {args.root}", flush=True)
    preparing = app.preparing()
    preparing.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        preparing.stop()
        server.server_close()
    return 0


def add_commands(sub: argparse._SubParsersAction) -> None:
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
