"""Commands for syncing with the NAS and reading the board status over USB."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..core.cli_support import DEFAULT_OUT, CliError
from .board import SECTOR_KIB, Board, BoardError, open_port
from .nas import SyncError, Unreachable
from .sync import (
    BOTH,
    DEFAULT_ENV,
    PULL,
    PUSH,
    SyncBusy,
    load_sync_config,
    run_sync,
)

EXIT_SYNC_INCOMPLETE = 1


EXIT_SYNC_OFFLINE = 3  # NAS unreachable: normal on a laptop, the systemd timer will retry


def cmd_sync(args: argparse.Namespace) -> int:
    """`dcipher sync`, `push`, `pull`: finished trips between this computer and the NAS."""
    try:
        config = load_sync_config(args.env)
        report = run_sync(config, args.out, args.direction, dry_run=args.dry_run)
    except SyncBusy:
        print("sync already running")
        return 0
    except Unreachable as exc:
        print(f"NAS unreachable, will retry later: {exc}", file=sys.stderr)
        return EXIT_SYNC_OFFLINE
    except SyncError as exc:
        raise CliError(str(exc)) from exc
    return 0 if report.ok else EXIT_SYNC_INCOMPLETE


def cmd_board_status(board: Board, _args: argparse.Namespace) -> int:
    """`dcipher board status`: firmware, poll list, archive."""
    info = board.info()
    print(f"firmware {info.firmware}, poll list {info.plan}")
    if info.store == "none":
        print("archive: none (no SD card, no internal flash): nothing is recorded")
        return 1
    store = "SD card" if info.store == "sd" else "internal flash" if info.store == "flash" else info.store
    print(f"archive on {store}: {info.sectors} sectors ({_gb(info.sectors * SECTOR_KIB / 1024)})")
    print(f"waiting for the NAS: {info.unsent} sectors ({info.unsent * SECTOR_KIB / 1024:.1f} MB)")
    print(f"overwritten before upload: {info.overwritten}, write errors: {info.write_errors}")
    return 0


def _gb(size_mb: float) -> str:
    return f"{size_mb / 1024:.1f} GB"


def cmd_board_sd(board: Board, _args: argparse.Namespace) -> int:
    """`dcipher board sd`: microSD state."""
    sd = board.sd()
    if sd.state != "ready":
        detail = "" if sd.detect is None else f" (detect pin {sd.detect})"
        print(f"SD card: {sd.state}{detail}")
        return 1
    print(f"SD card: ready, {_gb(sd.size_mb)}, archive {sd.card_id}{' (new)' if sd.formatted else ''}")
    print(f"ring: {sd.sectors} sectors ({_gb(sd.sectors * SECTOR_KIB / 1024)}), {sd.next_seq - 1} written")
    print(f"waiting for the NAS: {sd.unsent} sectors ({sd.unsent * SECTOR_KIB / 1024:.1f} MB)")
    print(f"overwritten before upload: {sd.overwritten}, found after the last checkpoint: {sd.rolled}")
    print(f"detect pin: {sd.detect}")
    return 0


def cmd_board_sd_check(board: Board, args: argparse.Namespace) -> int:
    """`dcipher board sd-check --erase`: writes and reads back blocks across the microSD, erasing its archive."""
    if not args.erase:
        raise CliError("sd-check erases the bus archive on the SD card: run it again with --erase")
    check = board.sd_check()
    if check.ok:
        print(f"SD card OK: {check.positions} blocks written and read back across {_gb(check.size_mb)}")
        print("new empty archive created")
        return 0
    if check.bad < 0:
        print("SD card FAILED: a write was refused", file=sys.stderr)
    else:
        print(
            f"SD card FAILED: {check.bad} of {check.positions} blocks read back wrong across {_gb(check.size_mb)} "
            "(fake capacity or faulty card)",
            file=sys.stderr,
        )
    return 1


BOARD_ACTIONS = {
    "status": cmd_board_status,
    "sd": cmd_board_sd,
    "sd-check": cmd_board_sd_check,
}


def cmd_board(args: argparse.Namespace) -> int:
    """`dcipher board <action>`: opens the USB port and runs the action."""
    try:
        board = Board(open_port(args.port))
        try:
            return BOARD_ACTIONS[args.action](board, args)
        finally:
            board.close()
    except BoardError as exc:
        raise CliError(str(exc)) from exc


def add_commands(sub: argparse._SubParsersAction) -> None:
    """Adds the sync and board commands to the command line."""
    for name, direction, label in (
        ("sync", BOTH, "copy finished trips both ways between this computer and the NAS"),
        ("push", PUSH, "send finished trips to the NAS"),
        ("pull", PULL, "fetch trips from the NAS"),
    ):
        y = sub.add_parser(name, help=label)
        y.add_argument("--out", type=Path, default=DEFAULT_OUT, help="sessions folder")
        y.add_argument("--env", type=Path, default=DEFAULT_ENV, help="file holding SYNC_URL and SYNC_TOKEN")
        y.add_argument("--dry-run", action="store_true", help="show what would be copied")
        y.set_defaults(func=cmd_sync, direction=direction)

    u = sub.add_parser("board", help="the board over USB: its status and its bus archive (no path to the bus)")
    u.add_argument(
        "action",
        choices=sorted(BOARD_ACTIONS),
        help="status (board and archive), sd (SD card), sd-check (capacity test)",
    )
    u.add_argument("--erase", action="store_true", help="sd-check: allow erasing the bus archive on the SD card")
    u.add_argument("--port", help="serial port (default: the plugged-in board)")
    u.set_defaults(func=cmd_board)
