"""dCipher: recording, identification, inventory, simulator, re-decoding, dashboard."""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import threading
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import can

from . import __version__
from .board import Board, BoardError, BoardTrip, import_trip, open_port, sha256_of
from .dash import STATIC_DIR, SessionStore, make_server
from .definitions import UDS_READ_DID, DefinitionError, Definitions, load
from .dids import DidScan, compare_report, compare_with_base, report, scan_dids
from .ingest import TripStore, make_ingest_server
from .poller import Poller, PollStats
from .recorder import Recorder
from .sim import SimulatedEcu, open_sim_sockets, serve
from .storage import RawLog, SessionDb, read_raw, utc_iso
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
from .transport import IsoTpClient, iface_kind, open_isotp_socket
from .videojobs import DEFAULT_CACHE_DAYS, DEFAULT_CACHE_GB, VideoService

DEFAULT_DEFS = Path(__file__).resolve().parents[2] / "definitions.yaml"
DEFAULT_OUT = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "voiture-ecu/sessions"
REAL_BUS_FLAG = "--transmit-on-real-bus"
EXIT_SYNC_INCOMPLETE = 1
EXIT_SYNC_OFFLINE = 3  # NAS injoignable : normal sur un laptop, le timer systemd réessaiera
SYNC_BUSY_ATTEMPTS = 15
SYNC_BUSY_WAIT_SECONDS = 2.0


class CliError(Exception):
    pass


def _stop_on_signals(stop: threading.Event) -> None:
    def handler(signum: int, frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGINT, handler)
    signal.signal(signal.SIGTERM, handler)


def _periodic_commit(stop: threading.Event, raw: RawLog, db: SessionDb) -> None:
    while not stop.wait(1.0):
        raw.flush()
        db.commit()


def check_emission_allowed(iface: str, kind: str, listen_only: bool, real_bus_ok: bool) -> None:
    """Règle du projet : émission libre sur vcan, ailleurs seulement sur demande explicite."""
    if listen_only or kind == "vcan" or real_bus_ok:
        return
    raise CliError(
        f"{iface} is not a virtual interface (type: {kind}). "
        f"Transmitting on a real bus requires {REAL_BUS_FLAG}, or use --listen-only."
    )


def _print_summary(defs: Definitions, recorder: Recorder, db: SessionDb, stats: PollStats | None) -> None:
    print(f"frames: {recorder.frames}  samples: {db.samples}  events: {db.events}")
    if recorder.error_frames:
        print(f"error frames: {recorder.error_frames}")
    if stats is None:
        return
    for s in defs.signals:
        st = stats.per_signal.get(s.name)
        if st is not None:
            refused = f"  refused {st.refused}" if st.refused else ""
            print(f"  {s.name:<16} {stats.rate(s.name):6.2f} /s  missed {st.misses}/{st.requests}{refused}")


def cmd_record(args: argparse.Namespace) -> int:
    defs = load(args.defs)
    check_emission_allowed(args.iface, iface_kind(args.iface), args.listen_only, args.transmit_on_real_bus)
    args.out.mkdir(parents=True, exist_ok=True)
    name = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    mode = "listen" if args.listen_only else args.mode
    raw = RawLog(args.out / f"{name}.log")
    db = SessionDb(
        args.out / f"{name}.sqlite", defs, iface=args.iface, mode=mode, raw_file=raw.path.name, tool_version=__version__
    )
    recorder = Recorder(defs, raw, db, args.iface)
    bus = can.Bus(interface="socketcan", channel=args.iface)
    notifier = can.Notifier(bus, [recorder])
    stop = threading.Event()
    _stop_on_signals(stop)
    committer = threading.Thread(target=_periodic_commit, args=(stop, raw, db), daemon=True)
    committer.start()
    stats = None
    identity = None
    print(f"session {name} on {args.iface} ({mode}) → {args.out}")
    try:
        if args.listen_only:
            stop.wait(args.duration)
        else:
            client = IsoTpClient(open_isotp_socket(args.iface, defs.tx_id, defs.rx_id, defs.padding), defs.tx_id)
            try:
                poller = Poller(defs, client, on_event=lambda e: recorder.add_events([e]))
                identity = poller.identify(uds=not args.no_uds)
                if mode == "poll":
                    stats = poller.run(stop, args.duration)
            finally:
                client.close()
    finally:
        stop.set()
        time.sleep(0.2)  # dernières trames en vol
        notifier.stop()
        bus.shutdown()
        committer.join()
        raw.close()
        db.close()
    _print_summary(defs, recorder, db, stats)
    if identity is not None:
        print(identity.report())
    print(f"raw: {raw.path}\ndecoded: {db.path}")
    return 0


def cmd_sim(args: argparse.Namespace) -> int:
    physical, functional = open_sim_sockets(args.iface)
    stop = threading.Event()
    _stop_on_signals(stop)
    if args.duration is not None:
        threading.Timer(args.duration, stop.set).start()
    print(f"simulated ECU on {args.iface} (0x7E0/0x7DF → 0x7E8), Ctrl-C to stop")
    try:
        handled = serve(physical, functional, SimulatedEcu(), stop, time.monotonic)
    finally:
        physical.close()
        functional.close()
    print(f"requests handled: {handled}")
    return 0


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
    recorder = Recorder(defs, None, db, frames[0].iface)
    for frame in frames:
        recorder.handle(frame)
    db.close(ended_utc=utc_iso(frames[-1].ts))
    _print_summary(defs, recorder, db, None)
    print(f"decoded: {out}")
    return 0


def cmd_dids(args: argparse.Namespace) -> int:
    defs = load(args.defs)
    check_emission_allowed(args.iface, iface_kind(args.iface), False, args.transmit_on_real_bus)
    args.out.mkdir(parents=True, exist_ok=True)
    client = IsoTpClient(open_isotp_socket(args.iface, defs.tx_id, defs.rx_id, defs.padding), defs.tx_id)
    try:
        scan = scan_dids(client, timeout=defs.timeout, min_interval=defs.min_interval)
    finally:
        client.close()
    known = {s.name: s.ident for s in defs.signals if s.service == UDS_READ_DID}
    print(report(scan, known))
    path = args.out / f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}.dids.json"
    path.write_text(json.dumps(scan.to_json(), indent=1) + "\n", encoding="utf-8")
    print(f"inventory: {path}")
    return 0


def cmd_dids_compare(args: argparse.Namespace) -> int:
    try:
        scan = DidScan.from_json(json.loads(args.inventory.read_text(encoding="utf-8")))
        candidates = compare_with_base(scan, args.database)
    except (ValueError, KeyError, zipfile.BadZipFile) as exc:
        raise CliError(f"comparison failed: {exc}") from exc
    print(compare_report(scan, candidates, args.top))
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    token = args.token_file.read_text(encoding="utf-8").strip()
    if len(token) < 32:
        raise CliError(f"token in {args.token_file} too short (32 characters at least)")
    server = make_ingest_server(TripStore(args.root, load(args.defs)), token, args.host, args.port)
    print(f"trip reception on http://{args.host}:{server.server_address[1]}/ → {args.root}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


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
    """Tableau de bord, réception et synchro des trajets, redécodage : rien de tout cela n'ouvre le bus."""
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

    g = sub.add_parser("ingest", help="receive trips uploaded by the board (no path to the bus)")
    g.add_argument("--root", type=Path, required=True, help="folder holding sessions/, rejected/, index/, status/")
    g.add_argument("--token-file", type=Path, required=True)
    g.add_argument("--host", default="127.0.0.1")
    g.add_argument("--port", type=int, default=8766)
    g.add_argument("--defs", type=Path, default=DEFAULT_DEFS)
    g.set_defaults(func=cmd_ingest)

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

    r = sub.add_parser("record", help="poll the ECU and record a session")
    r.add_argument("--iface", default="vcan0")
    r.add_argument("--defs", type=Path, default=DEFAULT_DEFS)
    r.add_argument("--out", type=Path, default=DEFAULT_OUT)
    r.add_argument("--duration", type=float, default=None, help="seconds (default: until Ctrl-C)")
    r.add_argument("--listen-only", action="store_true", help="transmit nothing, record the bus")
    r.add_argument(REAL_BUS_FLAG, action="store_true", help="allow transmitting on a non-virtual interface")
    r.add_argument("--no-uds", action="store_true", help="do not scan UDS identifiers F180–F19F")
    r.set_defaults(func=cmd_record, mode="poll")

    i = sub.add_parser("identify", help="identification only (J1): mode 09, supported PIDs, UDS F180–F19F")
    i.add_argument("--iface", default="vcan0")
    i.add_argument("--defs", type=Path, default=DEFAULT_DEFS)
    i.add_argument("--out", type=Path, default=DEFAULT_OUT)
    i.add_argument(REAL_BUS_FLAG, action="store_true", help="allow transmitting on a non-virtual interface")
    i.add_argument("--no-uds", action="store_true", help="do not scan UDS identifiers F180–F19F")
    i.set_defaults(func=cmd_record, mode="identify", listen_only=False, duration=None)

    s = sub.add_parser("sim", help="simulated ECU (vcan interface only)")
    s.add_argument("--iface", default="vcan0")
    s.add_argument("--duration", type=float, default=None)
    s.set_defaults(func=cmd_sim)

    n = sub.add_parser("dids", help="inventory of the identifiers the ECU advertises (read-only)")
    n.add_argument("--iface", default="vcan0")
    n.add_argument("--defs", type=Path, default=DEFAULT_DEFS)
    n.add_argument("--out", type=Path, default=DEFAULT_OUT)
    n.add_argument(REAL_BUS_FLAG, action="store_true", help="allow transmitting on a non-virtual interface")
    n.set_defaults(func=cmd_dids)

    c = sub.add_parser("dids-compare", help="compare an inventory with a database's files (zip, nothing is extracted)")
    c.add_argument("inventory", type=Path)
    c.add_argument("database", type=Path)
    c.add_argument("--top", type=int, default=12)
    c.set_defaults(func=cmd_dids_compare)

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
