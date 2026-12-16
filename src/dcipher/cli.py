"""dCipher: recording, identification, inventory, simulator, re-decoding, dashboard."""

from __future__ import annotations

import argparse
import importlib
import sys
from pathlib import Path

from . import __version__
from .core.cli_support import DEFAULT_DEFS, DEFAULT_OUT, CliError
from .infrastructure.definitions.definition_error import DefinitionError
from .infrastructure.definitions.definitions_file import DefinitionsFile
from .infrastructure.sessions.frame_recorder import FrameRecorder
from .infrastructure.sessions.raw_log import RawLog
from .infrastructure.sessions.session_db import SessionDb
from .viewer.sessions import SessionStore
from .viewer.webserver import STATIC_DIR, make_server
from .web.http.access import Access

# Each module declares its commands. Without python-can (NAS), the bus commands are simply missing.
COMMAND_MODULES = ("dcipher.logger.commands", "dcipher.server.commands", "dcipher.board.commands")
OPTIONAL_DEPENDENCIES = {"can"}


def cmd_redecode(args: argparse.Namespace) -> int:
    """`dcipher redecode`: a session decoded again from its raw log with the current definitions."""
    defs = DefinitionsFile(args.defs).read()
    frames = list(RawLog.read(args.raw))
    if not frames:
        raise CliError(f"no readable frame in {args.raw}")
    out = args.out or args.raw.with_suffix(".redecode.sqlite")
    if args.overwrite:
        if not out.name.endswith(".redecode.sqlite"):
            raise CliError(f"--overwrite only replaces a .redecode.sqlite file, not {out.name}")
        for suffix in ("", "-wal", "-shm"):
            out.with_name(out.name + suffix).unlink(missing_ok=True)
    db = SessionDb(
        out,
        defs,
        iface=frames[0].iface,
        mode="redecode",
        raw_file=args.raw.name,
        tool_version=__version__,
        started_utc=SessionDb.utc_iso(frames[0].ts),
    )
    recorder = FrameRecorder(defs, None, db, frames[0].iface)
    for frame in frames:
        recorder.handle(frame)
    db.close(ended_utc=SessionDb.utc_iso(frames[-1].ts))
    recorder.print_counts()
    print(f"decoded: {out}")
    return 0


def cmd_dash(args: argparse.Namespace) -> int:
    """`dcipher dash`: the dashboard web server."""
    if not (STATIC_DIR / "index.html").is_file():
        raise CliError(f"interface files missing from {STATIC_DIR}")
    server = make_server(
        SessionStore(args.out, DefinitionsFile(args.defs).read()),
        args.host,
        args.port,
        tuple(args.allowed_host),
        board_status=args.board_status,
        allow_from=Access.parse_networks(args.allow_from),
    )
    print(f"dashboard: http://{args.host}:{server.server_address[1]}/ (read-only, Ctrl-C to stop)")
    print(f"sessions: {args.out}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        server.server_close()
    return 0


def _add_viewing_commands(sub: argparse._SubParsersAction) -> None:
    """Dashboard and recomputation: neither one opens the bus."""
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


def build_parser() -> argparse.ArgumentParser:
    """The command line, every command module included."""
    p = argparse.ArgumentParser(prog="dcipher", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in COMMAND_MODULES:
        try:
            module = importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name not in OPTIONAL_DEPENDENCIES:
                raise
            continue
        module.add_commands(sub)
    _add_viewing_commands(sub)
    return p


def main(argv: list[str] | None = None) -> int:
    """Entry point: runs the command, an expected error becomes a message and exit code."""
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (CliError, DefinitionError, FileExistsError, OSError) as exc:
        print(f"dcipher: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
