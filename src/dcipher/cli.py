"""dCipher: recording, identification, inventory, simulator, re-decoding, dashboard."""

from __future__ import annotations

import argparse
import importlib
import sys
from pathlib import Path

from . import __version__
from .core.cli_support import DEFAULT_DEFS, DEFAULT_OUT, CliError
from .core.definitions import DefinitionError, load
from .core.frames import FrameRecorder, print_frame_counts
from .core.storage import SessionDb, read_raw, utc_iso
from .server.videojobs import DEFAULT_CACHE_DAYS, DEFAULT_CACHE_GB, VideoService
from .viewer.sessions import SessionStore
from .viewer.webserver import STATIC_DIR, make_server

# Chaque module déclare ses commandes. Sans python-can (NAS), les commandes du bus sont simplement absentes.
COMMAND_MODULES = ("dcipher.logger.commands", "dcipher.server.commands", "dcipher.sync.commands")
OPTIONAL_DEPENDENCIES = {"can"}


def cmd_redecode(args: argparse.Namespace) -> int:
    defs = load(args.defs)
    frames = list(read_raw(args.raw))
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
        started_utc=utc_iso(frames[0].ts),
    )
    recorder = FrameRecorder(defs, None, db, frames[0].iface)
    for frame in frames:
        recorder.handle(frame)
    db.close(ended_utc=utc_iso(frames[-1].ts))
    print_frame_counts(recorder, db)
    print(f"decoded: {out}")
    return 0


def cmd_dash(args: argparse.Namespace) -> int:
    if not (STATIC_DIR / "index.html").is_file():
        raise CliError(f"interface files missing from {STATIC_DIR}")
    video = (
        VideoService(args.video_cache, args.out, args.defs, max_gb=args.video_cache_gb, max_days=args.video_cache_days)
        if args.video_cache
        else None
    )
    server = make_server(
        SessionStore(args.out, load(args.defs)),
        args.host,
        args.port,
        tuple(args.allowed_host),
        video=video,
        board_status=args.board_status,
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
    """Tableau de bord et recalcul : ni l'un ni l'autre n'ouvre le bus."""
    b = sub.add_parser("dash", help="local dashboard: live, replay, stats (read-only)")
    b.add_argument("--out", type=Path, default=DEFAULT_OUT, help="sessions folder")
    b.add_argument("--defs", type=Path, default=DEFAULT_DEFS)
    b.add_argument("--host", default="127.0.0.1")
    b.add_argument("--port", type=int, default=8765)
    b.add_argument("--allowed-host", action="append", default=[], help="name accepted in the Host header (repeatable)")
    b.add_argument("--video-cache", type=Path, help="NAS only: enable video export (iGPU), cached in this folder")
    b.add_argument("--video-cache-gb", type=float, default=DEFAULT_CACHE_GB, help="oldest videos removed beyond this")
    b.add_argument("--video-cache-days", type=float, default=DEFAULT_CACHE_DAYS, help="videos removed after this")
    b.add_argument("--board-status", type=Path, help="NAS only: show the board state from this device.json")
    b.set_defaults(func=cmd_dash)

    d = sub.add_parser("redecode", help="rebuild the decoded layer from a raw capture")
    d.add_argument("raw", type=Path)
    d.add_argument("--defs", type=Path, default=DEFAULT_DEFS)
    d.add_argument("--out", type=Path, default=None)
    d.add_argument("--overwrite", action="store_true", help="replace an existing .redecode.sqlite")
    d.set_defaults(func=cmd_redecode)


def build_parser() -> argparse.ArgumentParser:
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
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (CliError, DefinitionError, FileExistsError, OSError) as exc:
        print(f"dcipher : {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
