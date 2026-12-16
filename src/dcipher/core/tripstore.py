"""The NAS data folder: whole-bus archive, trips cut from it, board status, trip dating.

The archive (`archive/<card>/`, `archive.py`) is cut into trips under `bus/<card>/` (`captures.py`); trips are
published in `sessions/`. Receiving a chunk (`archive.receive`) and cutting it (`cut`) are separate steps: the reception
service acknowledges the board in between. Used by the NAS reception service. No path to the bus.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .. import __version__
from .archive import ArchiveResult, ArchiveStore, Written
from .captures import IFACE, CaptureStore
from .decoder import Event
from .definitions import Definitions
from .frames import FrameRecorder
from .storage import RawFrame, RawLog, SessionDb, utc_iso
from .tripfile import (
    ANCHOR,
    CLOCK_CAN_ID,
    CLOCK_MIN_BYTES,
    RECEPTION,
    SAME_BOOT,
    TIME_ANCHOR,
    VEHICLE_CLOCK,
    Trip,
    TripFrame,
    TripReader,
    TripTime,
)

SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")


RETRY_SECONDS = 300.0  # before a failed cutting is taken up again


MAX_ANCHOR_AHEAD_SECONDS = 3600.0  # a start in the future: wrong anchor, not trusted


MAX_CLOCK_AGE_SECONDS = 2 * 365 * 86400.0  # counter reset (battery?): the computed date would be absurd


CLOCK_RESET_SECONDS = 86400.0


# Real time = offset + counter minutes × 60. Starting value drawn from the laptop captures; the counter
# drifts: each well-dated trip recalibrates it (TripStore.calibrate, docs/reception.md).
CLOCK_SEED_OFFSET_S = 1465097376.7


# Added by the NAS to each line of `status/wakes.jsonl` (save_wakes).
WAKE_STAMPS = ("first_received", "received")
# Kept from each board boot in `status/boots.jsonl` (save_status).
BOOT_FIELDS = ("received", "boot", "uptime_ms", "reset", "crash", "sleep", "firmware")
# Kept from each status that reports the internal RAM, in `status/heap.jsonl` (save_status): the board sends one every
# 30 s during a connection, each low point is dated to within that. The CPU load since boot goes with it, and so do
# the upload outcome (last error, upload and loss counters, sectors left to send as `unsent`) and the OTA state: the
# next status would otherwise overwrite a failed upload that a second attempt recovered. What the board did since its
# boot goes with it too (frames, captures, polling counters, phase, boot reason): `device.json` only keeps the last
# status, which the next wake-up overwrites.
HEAP_FIELDS = (
    "received",
    "boot",
    "uptime_ms",
    "reset",
    "phase",
    "frames",
    "captures",
    "poll",
    "state",
    "upload_done",
    "rssi",
    "ssid",
    "relay",
    "heap",
    "cpu",
    "last_error",
    "archive_uploads_ok",
    "archive_uploads_failed",
    "archive_lost",
    "ota",
)


def _is_count(value: Any) -> bool:
    """A non-negative integer, not a boolean."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _atomic_bytes(path: Path, data: bytes) -> None:
    temp = path.with_name(f".{path.name}.tmp")
    with temp.open("wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    temp.replace(path)


def trip_start(trip: Trip, boot_id: int, uptime_ms: int, now: float, clock_offset: float | None = None) -> TripTime:
    """Start time, from the most reliable source to the least.

    Anchor written in the trip, then server time if the board has not restarted since, then the vehicle minute
    counter (to the nearest minute). As a last resort, the reception time: only the duration is reliable.
    """
    anchored = trip.anchored_start
    if anchored is not None and anchored <= now + MAX_ANCHOR_AHEAD_SECONDS:
        return TripTime(anchored, False, ANCHOR)
    if boot_id == trip.boot_id and uptime_ms >= trip.start_uptime_ms:
        return TripTime(now - (uptime_ms - trip.start_uptime_ms) / 1000, False, SAME_BOOT)
    reading = trip.clock_reading
    if clock_offset is not None and reading is not None:
        start = clock_offset + reading[1] * 60 - reading[0] / 1000
        if now - MAX_CLOCK_AGE_SECONDS <= start <= now + MAX_ANCHOR_AHEAD_SECONDS:
            return TripTime(start, False, VEHICLE_CLOCK)
    return TripTime(now - trip.duration_s, True, RECEPTION)


@dataclass
class _Decoded:
    """Read while decoding a trip: first reading of the minute counter, duration."""

    clock_reading: tuple[int, int] | None = None
    duration_s: float = 0.0


class TripStore:
    """The data folder of the reception service: everything it receives and the trips it publishes."""

    def __init__(self, root: Path, defs: Definitions) -> None:
        self.root = root
        self.defs = defs
        self.sessions = root / "sessions"
        self.status = root / "status"
        for folder in (self.sessions, self.status):
            folder.mkdir(parents=True, exist_ok=True)
        self.archive = ArchiveStore(root / "archive")
        self._bus: dict[str, CaptureStore] = {}
        self._failed: dict[str, float] = {}  # cards whose cutting failed, and when
        # A card of the archive without any cut capture yet is resumed too: its cutting may have been waiting.
        parents = [root / "bus", root / "archive"]
        cards = {f.name for parent in parents if parent.is_dir() for f in parent.iterdir() if f.is_dir()}
        for card in sorted(cards):
            self._bus_store(card).resume()

    def _bus_store(self, card: str) -> CaptureStore:
        store = self._bus.get(card)
        if store is None:
            store = CaptureStore(
                self.root / "bus" / card,
                self.sessions,
                self.defs,
                self._date,
                self._allocate,
                self._publish,
                self.root / "archive" / card,
            )
            self._bus[card] = store
        return store

    def receive_archive(
        self, card: str, first: int, body: bytes, boot: int = 0, uptime_ms: int = 0, now: float | None = None
    ) -> ArchiveResult:
        """A chunk of the whole-bus archive: kept, then cut into trips."""
        result = self.archive.receive(card, first, body)
        self.cut(card, result.written, boot, uptime_ms, now)
        return result

    def cut(self, card: str, written: Written, boot: int = 0, uptime_ms: int = 0, now: float | None = None) -> None:
        """What the archive just wrote (`ArchiveResult.written`) cut into trips.

        Can last as long as decoding a whole trip, or rewriting a reopened one: the reception service calls it after
        acknowledging the board. After a failure, nothing to do here: `settle` takes the cutting up again from the
        archive, which has this chunk.
        """
        if card in self._failed:
            return
        with self._watched(card, now):
            bus = self._bus_store(card)
            for stem, offset, data in written:
                bus.received(stem, offset, data, boot, uptime_ms, now)

    @contextlib.contextmanager
    def _watched(self, card: str, now: float | None) -> Iterator[None]:
        """A failure that is not the capture's fault (full disk, memory) is noted for `_recover`: it leaves the card's
        cutting in an unknown state."""
        try:
            yield
        except (OSError, MemoryError, sqlite3.OperationalError):
            self._failed[card] = time.time() if now is None else now
            raise

    def _recover(self, card: str, now: float) -> None:
        """The card's cutting starts again from the archive, as after a restart of the service."""
        with self._watched(card, now):
            if (stale := self._bus.pop(card, None)) is not None:
                stale.close()
            self._bus_store(card).resume()
        del self._failed[card]
        print(f"ingest: cutting of {card} taken up again from the archive", flush=True)

    def session_ids(self) -> set[str]:
        """The trips being received: they will still change."""
        # A copy: the cutting thread may add a card meanwhile.
        return set().union(*(store.session_ids() for store in list(self._bus.values())))

    def settle(self, now: float | None = None) -> None:
        """To call regularly: the board may have lost power without saying anything."""
        at = time.time() if now is None else now
        for card in sorted({*self._bus, *self._failed}):
            if card in self._failed:
                if at - self._failed[card] < RETRY_SECONDS:
                    continue
                self._recover(card, at)
            with self._watched(card, at):
                self._bus[card].settle(at)

    def _date(self, trip: Trip, boot_id: int, uptime_ms: int, now: float) -> TripTime:
        return trip_start(trip, boot_id, uptime_ms, now, self.clock_offset())

    def _allocate(self, start: float) -> str:
        return self._free_id(start)[0]

    def _publish(self, session_id: str, built: Path, truncated: bool, time_info: TripTime) -> None:
        """A trip the cutting just closed: the original first, the decoding is redone."""
        trip_file = self.sessions / f"{session_id}.bin"
        built.replace(trip_file)
        found = _Decoded()
        try:
            self._decode(session_id, trip_file, truncated, time_info, found)
        except (sqlite3.Error, OSError, ValueError) as exc:
            print(f"ingest: cannot decode {session_id}: {exc}", flush=True)
        finally:
            self.calibrate(found.clock_reading, time_info)

    def _free_id(self, start: float) -> tuple[str, float]:
        """One more second if the identifier is taken: two trips never overwrite each other."""
        while True:
            session_id = datetime.fromtimestamp(start, UTC).strftime("%Y%m%dT%H%M%SZ")
            taken = any((self.sessions / f"{session_id}{suffix}").exists() for suffix in (".bin", ".sqlite", ".log"))
            if not taken and session_id not in self.session_ids():
                return session_id, start
            start += 1.0

    def clock_offset(self) -> float:
        """Calibrated offset between the vehicle minute counter and real time (s)."""
        try:
            return float(json.loads((self.status / "clock.json").read_text(encoding="utf-8"))["offset_s"])
        except (OSError, ValueError, KeyError, TypeError):
            return CLOCK_SEED_OFFSET_S

    def set_clock_offset(self, offset: float, minutes: int = 0) -> None:
        """Stores the calibrated offset of the minute counter."""
        _atomic_bytes(self.status / "clock.json", json.dumps({"offset_s": offset, "minutes": minutes}).encode())

    def _stored_clock_minutes(self) -> int:
        try:
            return int(json.loads((self.status / "clock.json").read_text(encoding="utf-8"))["minutes"])
        except (OSError, ValueError, KeyError, TypeError):
            return 0

    def calibrate(self, reading: tuple[int, int] | None, time_info: TripTime) -> None:
        """Recalibrates the counter on a well-dated trip. An old trip sent again must not move the calibration back.

        `reading`: first reading of the trip's minute counter (`Trip.clock_reading`).
        """
        if reading is None or time_info.source not in (ANCHOR, SAME_BOOT):
            return
        offset = time_info.start + reading[0] / 1000 - reading[1] * 60
        if reading[1] >= self._stored_clock_minutes() or abs(offset - self.clock_offset()) > CLOCK_RESET_SECONDS:
            self.set_clock_offset(offset, reading[1])

    def _decode(self, session_id: str, trip_file: Path, truncated: bool, time_info: TripTime, found: _Decoded) -> None:
        """The trip read back in blocks from its file and decoded into its database.

        `found` receives what is read along the way, even if decoding fails.
        """
        start, approximate = time_info.start, time_info.approximate
        reader = TripReader(trip_file)
        trip = reader.header
        base = self.sessions / session_id
        temp = base.with_name(f".{session_id}.sqlite.tmp")
        for leftover in (temp, temp.with_name(temp.name + "-wal"), temp.with_name(temp.name + "-shm")):
            leftover.unlink(missing_ok=True)
        db = SessionDb(
            temp,
            self.defs,
            iface=IFACE,
            mode=trip.mode,
            raw_file=f"{session_id}.log",
            tool_version=f"{__version__} board {trip.firmware}",
            started_utc=utc_iso(start),
        )
        raw = RawLog(base.with_suffix(".log"))
        recorder = FrameRecorder(self.defs, raw, db, IFACE)
        extra = []
        for record in reader:
            if isinstance(record, TripFrame):
                recorder.handle(RawFrame(start + record.ms / 1000, IFACE, record.can_id, False, False, record.data))
                found.duration_s = record.ms / 1000
                clock = record.can_id == CLOCK_CAN_ID and len(record.data) >= CLOCK_MIN_BYTES
                if clock and found.clock_reading is None:
                    found.clock_reading = (record.ms, int.from_bytes(record.data[1:4], "big"))
            elif record.kind != TIME_ANCHOR:
                extra.append(Event(start + record.ms / 1000, record.kind, record.detail))
        raw.close()
        if truncated:
            extra.append(Event(start + found.duration_s, "truncated_trip", "last record cut"))
        if approximate:
            extra.append(Event(start, "time_approx", "board restarted since the trip: approximate time"))
        if time_info.source == VEHICLE_CLOCK:
            extra.append(Event(start, "time_vehicle_clock", "date drawn from the vehicle minute counter"))
        recorder.add_events(extra)
        db.close(ended_utc=utc_iso(start + found.duration_s))
        # The dashboard reads from a read-only mount: no more WAL on a finished trip.
        with sqlite3.connect(temp) as conn:
            conn.execute("PRAGMA journal_mode=DELETE")
        conn.close()
        temp.replace(base.with_suffix(".sqlite"))

    def save_status(self, status: dict[str, Any], now: float | None = None) -> int | None:
        """Last board status (`device.json`); on each new boot, one more line in `boots.jsonl`; on each status with
        `heap`, one more line in `heap.jsonl`; the wake-up records it carries in `wakes.jsonl` (save_wakes).

        The status only describes the current boot and its last moment: without these histories, the reason for a
        restart on the road, the internal RAM low points of a connection and a failed upload would be overwritten by
        the next status. Returns what save_wakes returns: the acknowledgement of the wake-up records.
        """
        received = utc_iso(time.time() if now is None else now)
        ack = self.save_wakes(status.get("wakes"), received)
        stamped = {**{k: v for k, v in status.items() if k != "wakes"}, "received": received}
        path = self.status / "device.json"
        try:
            previous = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            previous = None
        boot = status.get("boot")
        if boot is not None and (not isinstance(previous, dict) or previous.get("boot") != boot):
            line = {key: stamped[key] for key in BOOT_FIELDS if key in stamped}
            with (self.status / "boots.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(line, ensure_ascii=False) + "\n")
        if isinstance(status.get("heap"), dict):
            line = {key: stamped[key] for key in HEAP_FIELDS if key in stamped}
            archive = status.get("archive")
            if isinstance(archive, dict) and "unsent" in archive:
                line["unsent"] = archive["unsent"]
            with (self.status / "heap.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(line, ensure_ascii=False) + "\n")
        _atomic_bytes(path, json.dumps(stamped, ensure_ascii=False, indent=1).encode())
        return ack

    def save_wakes(self, wakes: Any, received: str) -> int | None:
        """The board's wake-up records (firmware/components/tripcore/include/tripwake.h): one line per boot in
        `wakes.jsonl`, in the order they first arrived. A boot's record comes several times: while it is awake, then
        complete from the next boot; the complete one is kept (`slept` other than "awake"). `first_received` dates
        when the NAS first heard of the boot, `received` its last change.

        Returns the highest `seq` of the valid records received, for the board to drop them (`wakes_ack`); None if
        there is none.
        """
        if not isinstance(wakes, list):
            return None
        valid = [w for w in wakes if isinstance(w, dict) and _is_count(w.get("seq")) and _is_count(w.get("boot"))]
        if not valid:
            return None
        path = self.status / "wakes.jsonl"
        stored: dict[int, dict[str, Any]] = {}
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            lines = []
        for line in lines:
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if isinstance(record, dict) and _is_count(record.get("boot")):
                stored[record["boot"]] = record
        changed = False
        for wake in valid:
            old = stored.get(wake["boot"])
            if old is not None:
                if old.get("slept") != "awake" and wake.get("slept") == "awake":
                    continue  # an older version arriving late: the complete one stays
                if {k: v for k, v in old.items() if k not in WAKE_STAMPS} == wake:
                    continue
            first = old["first_received"] if old is not None and "first_received" in old else received
            stored[wake["boot"]] = {**wake, "first_received": first, "received": received}
            changed = True
        if changed:
            text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in stored.values())
            _atomic_bytes(path, text.encode())
        return max(w["seq"] for w in valid)
