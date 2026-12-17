"""The commands that read the recorded trips: dashboard and recomputation. Neither one opens the bus."""

import argparse
from pathlib import Path

from ..cli_error import CliError
from ..default_paths import DEFAULT_DEFS, DEFAULT_OUT
from ..infrastructure.definitions.definitions_file import DefinitionsFile
from ..web.http.access import Access
from .dashboard_app import STATIC_DIR, DashboardApp
from .redecode import Redecode


def cmd_redecode(args: argparse.Namespace) -> int:
    """`dcipher redecode`: a session decoded again from its raw log with the current definitions."""
    out = Redecode(DefinitionsFile(args.defs).read()).execute(args.raw, args.out, args.overwrite)
    print(f"decoded: {out}")
    return 0


def cmd_dash(args: argparse.Namespace) -> int:
    """`dcipher dash`: the dashboard web server."""
    if not (STATIC_DIR / "index.html").is_file():
        raise CliError(f"interface files missing from {STATIC_DIR}")
    access = DashboardApp.access(args.host, tuple(args.allowed_host), Access.parse_networks(args.allow_from))
    app = DashboardApp(args.out, DefinitionsFile(args.defs).read(), args.board_status)
    server = app.server((args.host, args.port), access)
    print(f"dashboard: http://{args.host}:{server.server_address[1]}/ (read-only, Ctrl-C to stop)")
    print(f"sessions: {args.out}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()
    return 0


def add_commands(sub: argparse._SubParsersAction) -> None:
    """Adds `dash` and `redecode` to the `dcipher` command."""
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
