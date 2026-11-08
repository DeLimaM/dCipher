"""Commandes de synchro avec le NAS et de lecture de la carte par USB."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from ..core.cli_support import DEFAULT_DEFS, DEFAULT_OUT, CliError
from ..core.definitions import load
from ..core.tripstore import TripStore
from .board import Board, BoardError, BoardTrip, import_trip, open_port, sha256_of
from .sync import (
    BOTH,
    DEFAULT_ENV,
    PULL,
    PUSH,
    Nas,
    SyncBusy,
    SyncConfig,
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


def _local_store(args: argparse.Namespace) -> TripStore:
    args.out.mkdir(parents=True, exist_ok=True)
    return TripStore(args.out.parent, load(args.defs), args.out)


def _board_import(store: TripStore, trip: BoardTrip, body: bytes) -> bool:
    stored = import_trip(store, body)
    state = "already imported" if stored.duplicate else "imported"
    if stored.session_id.startswith("rejected-"):
        print(f"trip {trip.session}: unreadable, set aside in {store.rejected}")
        return False
    approx = " (approximate time)" if stored.approximate_time else ""
    print(f"trip {trip.session}: {state} as {stored.session_id}{approx}", flush=True)
    return True


def cmd_board_status(board: Board, args: argparse.Namespace) -> int:
    info = board.info()
    print(f"firmware {info.firmware}, definitions {info.defs}")
    print(f"trips waiting: {info.pending}")
    print(f"journal: {info.sectors} sectors, {info.overwritten} overwritten, {info.write_errors} write errors")
    return 0


def cmd_board_list(board: Board, args: argparse.Namespace) -> int:
    trips = board.trips()
    for trip in trips:
        print(f"trip {trip.session}: {trip.size / 1000:.1f} kB, {trip.sectors} sectors")
    print(f"{len(trips)} trip{'s' if len(trips) != 1 else ''} waiting on the board")
    return 0


def cmd_board_pull(board: Board, args: argparse.Namespace) -> int:
    store = _local_store(args)
    for trip in board.trips():
        _board_import(store, trip, board.read_trip(trip))
    print("the board keeps its trips until the NAS has them: use `dcipher board sync`")
    return 0


def _push_when_free(config: SyncConfig, folder: Path) -> None:
    """Le timer de synchro peut être en train de tourner : on attend qu'il ait fini."""
    for attempt in range(SYNC_BUSY_ATTEMPTS):
        try:
            run_sync(config, folder, PUSH)
            return
        except SyncBusy:
            if attempt + 1 == SYNC_BUSY_ATTEMPTS:
                raise
            time.sleep(SYNC_BUSY_WAIT_SECONDS)


def cmd_board_sync(board: Board, args: argparse.Namespace) -> int:
    config = load_sync_config(args.env)
    nas, store = Nas(config), _local_store(args)
    offset = nas.clock_offset()
    if offset is not None:
        store.set_clock_offset(offset)
    waiting: list[tuple[BoardTrip, str]] = []
    for trip in board.trips():
        body = board.read_trip(trip)
        sha = sha256_of(body)
        if nas.trip_known(sha):  # déjà reçu par le Wi-Fi, accusé perdu : pas de second exemplaire
            board.ack(trip.session, sha)
            print(f"trip {trip.session}: already on the NAS, released on the board", flush=True)
        elif _board_import(store, trip, body):
            waiting.append((trip, sha))
    if waiting:
        _push_when_free(config, args.out)
    unconfirmed = 0
    for trip, sha in waiting:
        if nas.trip_known(sha):
            board.ack(trip.session, sha)
            print(f"trip {trip.session}: confirmed by the NAS, released on the board", flush=True)
        else:
            unconfirmed += 1
            print(f"trip {trip.session}: not confirmed by the NAS, kept on the board", flush=True)
    return EXIT_SYNC_INCOMPLETE if unconfirmed else 0


BOARD_ACTIONS = {
    "status": cmd_board_status,
    "list": cmd_board_list,
    "pull": cmd_board_pull,
    "sync": cmd_board_sync,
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
        "action", choices=sorted(BOARD_ACTIONS), help="status, list, pull (import), sync (import, send, release)"
    )
    u.add_argument("--port", help="serial port (default: the plugged-in board)")
    u.add_argument("--out", type=Path, default=DEFAULT_OUT, help="sessions folder")
    u.add_argument("--env", type=Path, default=DEFAULT_ENV, help="file holding SYNC_URL and INGEST_TOKEN")
    u.add_argument("--defs", type=Path, default=DEFAULT_DEFS)
    u.set_defaults(func=cmd_board)
