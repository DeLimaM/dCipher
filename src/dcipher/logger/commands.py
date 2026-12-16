"""Commands that talk to the bus: recording, identification, inventory, simulator."""

from __future__ import annotations

import argparse
import json
import threading
import time
import zipfile
from datetime import UTC, datetime
from pathlib import Path

import can

from .. import __version__
from ..cli_error import CliError
from ..default_paths import DEFAULT_DEFS, DEFAULT_OUT
from ..domain.signals.definitions import Definitions
from ..domain.signals.signal import UDS_READ_DID
from ..infrastructure.definitions.definitions_file import DefinitionsFile
from ..infrastructure.sessions.raw_log import RawLog
from ..infrastructure.sessions.session_db import SessionDb
from ..stop_signal import stop_on_signals
from .dids import DidScan, compare_report, compare_with_base, report, scan_dids
from .poller import Poller, PollStats
from .recorder import Recorder
from .sim import SimulatedEcu, open_sim_sockets, serve
from .transport import IsoTpClient, iface_kind, open_isotp_socket

REAL_BUS_FLAG = "--transmit-on-real-bus"


def _periodic_commit(stop: threading.Event, raw: RawLog, db: SessionDb) -> None:
    while not stop.wait(1.0):
        raw.flush()
        db.commit()


def check_emission_allowed(iface: str, kind: str, listen_only: bool, real_bus_ok: bool) -> None:
    """Project rule: free transmission on vcan, elsewhere only on explicit request."""
    if listen_only or kind == "vcan" or real_bus_ok:
        return
    raise CliError(
        f"{iface} is not a virtual interface (type: {kind}). "
        f"Transmitting on a real bus requires {REAL_BUS_FLAG}, or use --listen-only."
    )


def _print_summary(defs: Definitions, recorder: Recorder, stats: PollStats | None) -> None:
    recorder.print_counts()
    if stats is None:
        return
    for s in defs.polled:
        st = stats.per_signal.get(s.name)
        if st is not None:
            refused = f"  refused {st.refused}" if st.refused else ""
            print(f"  {s.name:<16} {stats.rate(s.name):6.2f} /s  missed {st.misses}/{st.requests}{refused}")


def cmd_record(args: argparse.Namespace) -> int:
    """`dcipher record`: polls the calculator (or listens) and records a session."""
    defs = DefinitionsFile(args.defs).read()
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
    stop_on_signals(stop)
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
        time.sleep(0.2)  # last frames in flight
        notifier.stop()
        bus.shutdown()
        committer.join()
        raw.close()
        db.close()
    _print_summary(defs, recorder, stats)
    if identity is not None:
        print(identity.report())
    print(f"raw: {raw.path}\ndecoded: {db.path}")
    return 0


def cmd_sim(args: argparse.Namespace) -> int:
    """`dcipher sim`: simulated calculator on a vcan interface."""
    physical, functional = open_sim_sockets(args.iface)
    stop = threading.Event()
    stop_on_signals(stop)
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


def cmd_dids(args: argparse.Namespace) -> int:
    """`dcipher dids`: inventory of the calculator's identifiers, read-only."""
    defs = DefinitionsFile(args.defs).read()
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
    """`dcipher dids-compare`: an inventory compared with the DDT database files."""
    try:
        scan = DidScan.from_json(json.loads(args.inventory.read_text(encoding="utf-8")))
        candidates = compare_with_base(scan, args.database)
    except (ValueError, KeyError, zipfile.BadZipFile) as exc:
        raise CliError(f"comparison failed: {exc}") from exc
    print(compare_report(scan, candidates, args.top))
    return 0


def add_commands(sub: argparse._SubParsersAction) -> None:
    """Adds the bus commands to the command line."""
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
