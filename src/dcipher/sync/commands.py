"""Commandes de synchro avec le NAS et de lecture de la carte par USB."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..core.cli_support import DEFAULT_DEFS, DEFAULT_OUT, CliError
from .board import SECTOR_KIB, Board, BoardError, open_port, sha256_of
from .sync import (
    BOTH,
    DEFAULT_ENV,
    PULL,
    PUSH,
    Nas,
    SyncBusy,
    SyncError,
    Unreachable,
    load_sync_config,
    run_sync,
)

EXIT_SYNC_INCOMPLETE = 1


EXIT_SYNC_OFFLINE = 3  # NAS injoignable : normal sur un laptop, le timer systemd réessaiera


SYNC_BUSY_ATTEMPTS = 15


SYNC_BUSY_WAIT_SECONDS = 2.0


def cmd_sync(args: argparse.Namespace) -> int:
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


def cmd_board_status(board: Board, args: argparse.Namespace) -> int:
    info = board.info()
    print(f"firmware {info.firmware}, definitions {info.defs}")
    print(f"captures waiting: {info.pending}")
    print(f"journal: {info.sectors} sectors, {info.overwritten} overwritten, {info.write_errors} write errors")
    return 0


def cmd_board_list(board: Board, args: argparse.Namespace) -> int:
    trips = board.trips()
    for trip in trips:
        print(f"capture {trip.session}: {trip.size / 1000:.1f} kB, {trip.sectors} sectors")
    print(f"{len(trips)} capture{'s' if len(trips) != 1 else ''} waiting on the board")
    return 0


def cmd_board_pull(board: Board, args: argparse.Namespace) -> int:
    """Copie de sécurité, sans décodage : découper en trajets est l'affaire du NAS."""
    folder = args.out.parent / "board-captures"
    folder.mkdir(parents=True, exist_ok=True)
    for trip in board.trips():
        body = board.read_trip(trip)
        path = folder / f"{sha256_of(body)}.bin"
        path.write_bytes(body)
        print(f"capture {trip.session}: copied to {path}", flush=True)
    print("the board keeps its captures until the NAS has them: use `dcipher board sync`")
    return 0


def cmd_board_sync(board: Board, args: argparse.Namespace) -> int:
    nas = Nas(load_sync_config(args.env))
    unconfirmed = 0
    for trip in board.trips():
        body = board.read_trip(trip)
        sha = sha256_of(body)
        if nas.trip_known(sha):  # déjà reçue par le Wi-Fi, accusé perdu : pas de second exemplaire
            board.ack(trip.session, sha)
            print(f"capture {trip.session}: already on the NAS, released on the board", flush=True)
            continue
        refused = nas.upload_capture(body, sha)
        if refused is None and nas.trip_known(sha):
            board.ack(trip.session, sha)
            print(f"capture {trip.session}: confirmed by the NAS, released on the board", flush=True)
        else:
            unconfirmed += 1
            print(f"capture {trip.session}: {refused or 'not confirmed'} on the NAS, kept on the board", flush=True)
    return EXIT_SYNC_INCOMPLETE if unconfirmed else 0


def _gb(size_mb: float) -> str:
    return f"{size_mb / 1024:.1f} GB"


def cmd_board_sd(board: Board, args: argparse.Namespace) -> int:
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
    "list": cmd_board_list,
    "pull": cmd_board_pull,
    "sync": cmd_board_sync,
    "sd": cmd_board_sd,
    "sd-check": cmd_board_sd_check,
}


def cmd_board(args: argparse.Namespace) -> int:
    try:
        board = Board(open_port(args.port))
        try:
            return BOARD_ACTIONS[args.action](board, args)
        finally:
            board.close()
    except BoardError as exc:
        raise CliError(str(exc)) from exc
    except SyncBusy as exc:
        raise CliError("another sync is still running, try again in a moment") from exc
    except Unreachable as exc:
        print(f"NAS unreachable, the board keeps its trips: {exc}", file=sys.stderr)
        return EXIT_SYNC_OFFLINE
    except SyncError as exc:
        raise CliError(str(exc)) from exc


def add_commands(sub: argparse._SubParsersAction) -> None:
    for name, direction, label in (
        ("sync", BOTH, "copy finished trips both ways between this computer and the NAS"),
        ("push", PUSH, "send finished trips to the NAS"),
        ("pull", PULL, "fetch trips from the NAS"),
    ):
        y = sub.add_parser(name, help=label)
        y.add_argument("--out", type=Path, default=DEFAULT_OUT, help="sessions folder")
        y.add_argument("--env", type=Path, default=DEFAULT_ENV, help="file holding SYNC_URL and INGEST_TOKEN")
        y.add_argument("--dry-run", action="store_true", help="show what would be copied")
        y.set_defaults(func=cmd_sync, direction=direction)

    u = sub.add_parser("board", help="the board over USB: status, list and import its trips (no path to the bus)")
    u.add_argument(
        "action",
        choices=sorted(BOARD_ACTIONS),
        help="status, list, pull (import), sync (import, send, release), sd (SD card), sd-check (capacity test)",
    )
    u.add_argument("--erase", action="store_true", help="sd-check: allow erasing the bus archive on the SD card")
    u.add_argument("--port", help="serial port (default: the plugged-in board)")
    u.add_argument("--out", type=Path, default=DEFAULT_OUT, help="sessions folder")
    u.add_argument("--env", type=Path, default=DEFAULT_ENV, help="file holding SYNC_URL and INGEST_TOKEN")
    u.add_argument("--defs", type=Path, default=DEFAULT_DEFS)
    u.set_defaults(func=cmd_board)
