"""Captures received from the board, and the trips drawn from them.

A capture is what the board recorded without interruption; it arrives in chunks (`append`) or whole, or both
(`finish` only adds what is missing). The received file is the only reference: its size is the offset confirmed to the
board, and it is never deleted. `TripCutter` decides trips as data comes in. An open trip fills up live; at its end,
it is rebuilt from the captures, without the minutes spent with the engine off.

The whole-bus archive (`archive.py`) writes its captures itself: `received` only cuts and decodes them, from
`data_dir`. Captures are read in blocks: memory use does not depend on their size.
No path to the bus.
"""

from __future__ import annotations

import copy
import json
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO, NamedTuple

from .. import __version__
from .decoder import Event
from .definitions import Definitions
from .frames import FrameRecorder
from .storage import RawFrame, RawLog, SessionDb, utc_iso
from .tripcut import CUT_AFTER_S, TAIL_S, TripCutter
from .tripfile import (
    ANCHOR,
    CHAINED,
    READ_BLOCK,
    RECEPTION,
    TIME_ANCHOR,
    VEHICLE_CLOCK,
    Trip,
    TripEvent,
    TripFormatError,
    TripFrame,
    TripReader,
    TripStream,
    TripTime,
    TripWriter,
    anchor_start,
    parse_header,
    parse_trip,
)

IFACE = "esp32"


MAX_CAPTURE_BYTES = 32 * 1024 * 1024  # more than the board's log


SETTLE_SECONDS = 150.0  # nothing received for this long: the engine has been off for more than 2 min, trip finished


# Board restarted with the engine running: its next capture starts ~4 s after the last record of the previous one
# (boot, then bus reopened).
CHAIN_GAP_S = 4.0


# Allowed gap between the chained time and the vehicle minute counter: one-minute resolution, plus calibration drift.
# Beyond that, the board stayed off longer than a restart: no chaining.
CHAIN_TOLERANCE_S = 90.0


# A capture is dated on its first chunk received, where its time anchor is often missing (written when the board
# receives the time, further on). The published trip re-dates it on that anchor, if it is no further than this from
# the time used for cutting.
REDATE_MAX_S = 90.0


class LiveResult(NamedTuple):
    offset: int
    session_id: str | None
    accepted: bool


Date = Callable[[Trip, int, int, float], TripTime]
Allocate = Callable[[float], str]
# Trip rebuilt in a temporary file of `sessions`: identifier, file, last capture cut, time.
Publish = Callable[[str, Path, bool, TripTime], bool]


@dataclass
class _OpenTrip:
    session_id: str
    t0: float
    source: str
    approximate: bool
    captures: list[str] = field(default_factory=list)
    done: bool = False  # already published: replayed after a restart, nothing to redo
    recorder: FrameRecorder | None = None
    raw: RawLog | None = None
    db: SessionDb | None = None


@dataclass
class _Settled:
    """Trip closed for lack of data: if the same capture resumes before the engine end, it continues."""

    trip: _OpenTrip
    stem: str
    last_engine: float
    last_ts: float


class CaptureStore:
    def __init__(
        self,
        folder: Path,
        sessions: Path,
        defs: Definitions,
        date: Date,
        allocate: Allocate,
        publish: Publish,
        *,
        data_dir: Path | None = None,
        cut: bool = True,
    ):
        """`data_dir`: where the captures are, if someone else writes them. `cut` false: captures kept, no trip."""
        self.folder = folder
        self.data_dir = data_dir or folder
        self.cut = cut
        self.trips = folder / "trips"
        self.sessions = sessions
        self.defs = defs
        self.date = date
        self.allocate = allocate
        self.publish = publish
        self._lock = threading.RLock()
        self._cutter = TripCutter()
        self._stream = TripStream()
        self._stem: str | None = None
        self._start = 0.0
        self._source = ""
        self._approximate = False
        self._mode = ""
        self._firmware = ""
        self._open: _OpenTrip | None = None
        self._settled: _Settled | None = None
        self._broken: set[str] = set()
        self._touched: list[str] = []
        self._decoded = True
        self._last_received = time.time()
        self.trips.mkdir(parents=True, exist_ok=True)

    # --------------------------------------------------------------------- files ----

    def _data(self, stem: str) -> Path:
        return self.data_dir / f"{stem}.bin"

    def _meta_path(self, stem: str) -> Path:
        return self.folder / f"{stem}.json"

    def _manifest(self, stem: str, t0: float) -> Path:
        """By starting capture and time: the same trip replayed lands on it, two distinct trips never do."""
        return self.trips / f"{stem}-{round(t0 * 1000)}.json"

    def _meta(self, stem: str) -> dict[str, Any] | None:
        try:
            meta = json.loads(self._meta_path(stem).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return meta if isinstance(meta, dict) else None

    def _size(self, stem: str) -> int:
        try:
            return self._data(stem).stat().st_size
        except OSError:
            return 0

    def _read(self, stem: str) -> bytes:
        return self._data(stem).read_bytes() if self._size(stem) else b""

    def _adopt(self, stem: str, meta: dict[str, Any]) -> None:
        self._stem, self._stream = stem, TripStream()
        self._start, self._source, self._approximate = (
            float(meta["start"]),
            str(meta["source"]),
            bool(meta["approximate"]),
        )
        self._mode, self._firmware = str(meta["mode"]), str(meta["firmware"])

    # -------------------------------------------------------------------- trips ----

    def _new_writer(self, trip: _OpenTrip) -> None:
        base = self.sessions / trip.session_id
        # Recovery: the session is rebuilt from the captures, a half-written database is not continued.
        for leftover in (base.with_suffix(".sqlite"), base.with_name(f"{trip.session_id}.sqlite-journal")):
            leftover.unlink(missing_ok=True)
        trip.db = SessionDb(
            base.with_suffix(".sqlite"),
            self.defs,
            iface=IFACE,
            mode=self._mode,
            raw_file=f"{trip.session_id}.log",
            tool_version=f"{__version__} carte {self._firmware}",
            started_utc=utc_iso(trip.t0),
            rollback_journal=True,
        )
        trip.raw = RawLog(base.with_suffix(".log"))
        trip.recorder = FrameRecorder(self.defs, trip.raw, trip.db, IFACE)

    def _write(self, record: TripFrame | TripEvent, ts: float) -> None:
        trip = self._open
        if trip is None or trip.recorder is None:
            return
        if isinstance(record, TripFrame):
            trip.recorder.handle(RawFrame(ts, IFACE, record.can_id, False, False, record.data))
        elif record.kind != TIME_ANCHOR:
            trip.recorder.add_events([Event(ts, record.kind, record.detail)])

    def _start_trip(self, t0: float) -> None:
        assert self._stem is not None
        path = self._manifest(self._stem, t0)
        if path.exists():  # replay after a restart: same identifier, and nothing to redo if it is published
            manifest = json.loads(path.read_text(encoding="utf-8"))
            session_id, done = str(manifest["session"]), bool(manifest["done"])
        else:
            session_id, done = self.allocate(t0), False
            path.write_text(json.dumps({"session": session_id, "done": False}), encoding="utf-8")
        self._open = _OpenTrip(session_id, t0, self._source, self._approximate, [self._stem], done)
        if not done:
            self._new_writer(self._open)
        self._touched.append(session_id)

    def _anchored_start(self, stem: str) -> float | None:
        return next((s for record in TripReader(self._data(stem)) if (s := anchor_start(record)) is not None), None)

    def _redated(self, trip: _OpenTrip) -> dict[str, tuple[float, str]]:
        """Start of each capture of the trip for the published file, and its source.

        The capture's time anchor if it arrived after the capture was dated; a chained capture follows the offset of
        the previous one. The metadata keep the cutting time: a replayed trip lands on its manifests.
        """
        starts: dict[str, tuple[float, str]] = {}
        shift = 0.0
        for stem in trip.captures:
            meta = self._meta(stem)
            assert meta is not None
            start, source = float(meta["start"]), str(meta["source"])
            new = start
            if source != ANCHOR:
                anchored = self._anchored_start(stem)
                if anchored is not None and abs(anchored - start) <= REDATE_MAX_S:
                    new, source = anchored, ANCHOR
                elif source == CHAINED:
                    new = start + shift
            shift = new - start
            starts[stem] = (new, source)
        return starts

    def _write_trip(self, trip: _OpenTrip, last_engine: float, out: BinaryIO) -> tuple[bool, TripTime]:
        """The trip found in its captures, from the first engine speed to the last plus a little.

        Bounds are read at the cutting time, records are written at the re-dated time (`_redated`); a capture that
        would overlap the previous one is pushed after it. Returns whether the end was cut, and the time of the
        published trip.
        """
        end = last_engine + TAIL_S
        starts = self._redated(trip)
        first, first_source = starts[trip.captures[0]]
        first_meta = self._meta(trip.captures[0])
        assert first_meta is not None
        t0 = trip.t0 + first - float(first_meta["start"])
        approximate = trip.approximate and any(source == RECEPTION for _, source in starts.values())
        writer: TripWriter | None = None
        truncated = False
        written: float | None = None
        for stem in trip.captures:
            meta = self._meta(stem)
            assert meta is not None
            start, (redated, _) = float(meta["start"]), starts[stem]
            reader = TripReader(self._data(stem))
            if writer is None:
                h = reader.header
                offset_ms = round((t0 - redated) * 1000)
                writer = TripWriter(out, Trip(h.mode, h.boot_id, h.session, h.start_uptime_ms + offset_ms, h.firmware))
            last_frame = None
            push: float | None = None
            for record in reader:
                ts = start + record.ms / 1000
                if isinstance(record, TripFrame):
                    last_frame = ts
                if not trip.t0 <= ts <= end:
                    continue
                at = redated + record.ms / 1000
                if push is None:
                    push = max(0.0, written - at) if written is not None else 0.0
                written = at + push
                ms = round((written - t0) * 1000)
                if isinstance(record, TripFrame):
                    writer.add(TripFrame(ms, record.can_id, record.data))
                else:
                    writer.add(TripEvent(ms, record.kind, record.detail))
            ends_inside = last_frame is not None and last_frame > end
            truncated = reader.truncated and not ends_inside  # cut after the end of the trip: no effect on it
        source = first_source if first_source == ANCHOR else trip.source
        return truncated, TripTime(t0, approximate, source)

    def _end_trip(self, last_engine: float) -> None:
        trip, self._open = self._open, None
        if trip is None or trip.done:
            return
        assert trip.raw is not None and trip.db is not None
        trip.raw.close()
        trip.db.suspend()
        built = self.sessions / f".{trip.session_id}.bin.tmp"
        with built.open("wb") as out:
            truncated, when = self._write_trip(trip, last_engine, out)
            out.flush()
            os.fsync(out.fileno())
        ok = self.publish(trip.session_id, built, truncated, when)
        self._manifest(trip.captures[0], trip.t0).write_text(
            json.dumps({"session": trip.session_id, "done": True}), encoding="utf-8"
        )
        self._decoded = self._decoded and ok

    def _stop_open_trip(self) -> None:
        cut = self._cutter.stop()
        if cut is not None:
            self._end_trip(cut.ts)

    def _ingest(self, data: bytes) -> None:
        if not self.cut:
            return
        for record in self._stream.feed(data):
            ts = self._start + record.ms / 1000
            if isinstance(record, TripFrame):
                for cut in self._cutter.feed(ts, record.can_id, record.data):
                    self._start_trip(cut.ts) if cut.started else self._end_trip(cut.ts)
            self._write(record, ts)
        if self._open is not None and self._open.db is not None and self._open.raw is not None:
            self._open.raw.flush()
            self._open.db.commit()

    # ------------------------------------------------------------------ captures ----

    def _begin(self, stem: str, header: Trip, when: TripTime) -> None:
        self._settled = None
        if when.approximate:  # uncertain date: impossible to know whether it extends the open trip
            self._stop_open_trip()
        trip = self._open
        prior = None
        if trip is not None:
            prior = {
                "t0": trip.t0,
                "source": trip.source,
                "approximate": trip.approximate,
                "session": trip.session_id,
                "captures": list(trip.captures),
                "last_engine": self._cutter.last_engine,
                "last_ts": self._cutter.last_ts,
            }
        meta = {
            "boot": header.boot_id,
            "start": when.start,
            "source": when.source,
            "approximate": when.approximate,
            "mode": header.mode,
            "firmware": header.firmware,
            "complete": False,
            "prior": prior,
        }
        self._meta_path(stem).write_text(json.dumps(meta), encoding="utf-8")
        (self.folder / "latest").write_text(stem, encoding="ascii")
        self._adopt(stem, meta)
        if trip is not None:
            trip.captures.append(stem)
            trip.approximate = trip.approximate or when.approximate

    def _chained(self, header: Trip, when: TripTime) -> TripTime:
        """Capture from another board boot, dated only by the minute counter: rather right after the previous capture
        in the archive, if the counter confirms it.

        A board that restarts on the road often sends its capture after another restart, hence without an exact
        time; to the nearest minute, it would overlap or leave a gap with its neighbours, and the trip would be cut.
        """
        if when.source != VEHICLE_CLOCK or self._stem is None or not self._cutter.last_ts:
            return when
        previous = self._meta(self._stem) or {}
        if previous.get("boot", header.boot_id) == header.boot_id:
            return when
        start = self._cutter.last_ts + CHAIN_GAP_S
        if abs(start - when.start) > CHAIN_TOLERANCE_S:
            return when
        return TripTime(start, False, CHAINED)

    def resume(self) -> None:
        """After a service restart: the state is recomputed from the last capture."""
        with self._lock:
            try:
                stem = (self.folder / "latest").read_text(encoding="ascii").strip()
            except OSError:
                return
            meta = self._meta(stem)
            if meta is None:
                return
            self._adopt(stem, meta)
            prior = meta.get("prior")
            if prior:
                manifest = json.loads(self._manifest(prior["captures"][0], prior["t0"]).read_text(encoding="utf-8"))
                self._cutter = TripCutter(True, prior["last_engine"], prior["last_ts"])
                trip = _OpenTrip(
                    prior["session"],
                    prior["t0"],
                    prior["source"],
                    prior["approximate"],
                    list(prior["captures"]),
                    bool(manifest["done"]),
                )
                self._open = trip
                if not trip.done:
                    self._new_writer(trip)
                    for earlier in trip.captures:
                        self._replay(earlier, trip)
                trip.captures.append(stem)
            self._ingest_file(stem)
            if self._open is not None and self._open.done and not meta.get("complete"):
                # Published by settle() before the restart, capture not finished: the rest must be able to attach to it.
                trip, cutter = self._open, self._cutter
                self._stop_open_trip()
                self._settled = _Settled(trip, stem, cutter.last_engine, cutter.last_ts)

    def _ingest_file(self, stem: str) -> None:
        if not self._size(stem):
            return
        with self._data(stem).open("rb") as fh:
            while block := fh.read(READ_BLOCK):
                self._ingest(block)

    def _replay(self, stem: str, trip: _OpenTrip, limit: int | None = None) -> None:
        """The records of a capture (its first `limit` bytes) rewritten into the open trip."""
        meta = self._meta(stem)
        assert meta is not None
        start = float(meta["start"])
        for record in TripReader(self._data(stem), limit):
            ts = start + record.ms / 1000
            if ts >= trip.t0:
                self._write(record, ts)

    def session_ids(self) -> set[str]:
        """The trip being received, to keep away from sync: it will still change."""
        trip = self._open
        return {trip.session_id} if trip is not None and not trip.done else set()

    def _session(self) -> str | None:
        return self._open.session_id if self._open is not None else None

    def append(
        self, boot: int, session: int, offset: int, chunk: bytes, uptime_ms: int, now: float | None = None
    ) -> LiveResult:
        """Adds a chunk. Refused if the board is not at the NAS offset: the answer tells it where to resume."""
        now = time.time() if now is None else now
        stem = f"{boot}-{session}"
        with self._lock:
            if stem in self._broken:
                raise TripFormatError("capture déjà refusée")
            current = self._size(stem)
            if offset != current:
                return LiveResult(current, self._session(), False)
            if current + len(chunk) > MAX_CAPTURE_BYTES:
                raise TripFormatError("capture trop longue")
            if self._meta(stem) is None:
                header = parse_header(chunk)
                if header.boot_id != boot or header.session != session:
                    raise TripFormatError("en-tête d'une autre capture")
                self._begin(stem, header, self.date(header, boot, uptime_ms, now))
            # On disk first: a trip that ends in this chunk is rebuilt from the capture.
            with self._data(stem).open("ab") as fh:
                fh.write(chunk)
            if stem == self._stem:
                try:
                    self._continue_settled(chunk, current)
                    self._ingest(chunk)
                except TripFormatError:
                    os.truncate(self._data(stem), current)  # the capture only contains valid data: recovery rereads it
                    self._broken.add(stem)
                    raise
            self._last_received = now
            return LiveResult(current + len(chunk), self._session(), True)

    def received(
        self, stem: str, offset: int, chunk: bytes, boot: int, uptime_ms: int, now: float | None = None
    ) -> None:
        """Chunk of a capture already written to `data_dir` by the archive, from `offset`: cut and decoded.

        The archive has already acknowledged it: an unreadable capture is only left out of the cutting.
        """
        now = time.time() if now is None else now
        with self._lock:
            if stem in self._broken:
                return
            try:
                if self._meta(stem) is None:
                    if offset:
                        raise TripFormatError("capture sans son début")
                    first = parse_trip(chunk)  # the whole chunk: a time anchor may already be in it
                    self._begin(stem, first, self._chained(first, self.date(first, boot, uptime_ms, now)))
                if stem == self._stem:
                    self._continue_settled(chunk, offset)
                    self._ingest(chunk)
            except TripFormatError as exc:
                self._broken.add(stem)
                print(f"ingest: capture {stem} écartée du découpage : {exc}", flush=True)
            self._last_received = now

    def finish(self, trip: Trip, body: bytes, when: TripTime, now: float) -> tuple[list[str], bool]:
        """The whole capture, hash checked: only adds the end that did not arrive live."""
        stem = f"{trip.boot_id}-{trip.session}"
        with self._lock:
            self._touched = [self._open.session_id] if self._open is not None and not self._open.done else []
            self._decoded = True
            known = self._read(stem)
            if known and not body.startswith(known):
                raise TripFormatError("capture différente de ce qui a été reçu")
            if self._meta(stem) is None:
                self._begin(stem, trip, when)
            tail = body[len(known) :]
            if tail:
                with self._data(stem).open("ab") as fh:
                    fh.write(tail)
            if stem == self._stem and tail:
                self._continue_settled(tail, len(known))
                self._ingest(tail)
            meta = self._meta(stem)
            assert meta is not None
            self._meta_path(stem).write_text(json.dumps({**meta, "complete": True}), encoding="utf-8")
            self._last_received = now
            return list(dict.fromkeys(self._touched)), self._decoded

    def settle(self, now: float | None = None) -> None:
        """To call regularly: the board may have lost power without saying anything."""
        now = time.time() if now is None else now
        with self._lock:
            if self._open is not None and now - self._last_received >= SETTLE_SECONDS:
                trip, stem, cutter = self._open, self._stem, self._cutter
                self._stop_open_trip()
                assert stem is not None
                self._settled = _Settled(trip, stem, cutter.last_engine, cutter.last_ts)

    def _continue_settled(self, chunk: bytes, known: int) -> None:
        """Live data was only delayed: the rest of the capture extends the trip closed by settle().

        Decided on the data time, like the cutting: if the chunk's first record falls less than CUT_AFTER_S after
        the last engine speed, the trip is reopened under the same identifier and rewritten from its captures, up to
        the incoming chunk (`known` bytes of the current capture).
        """
        settled = self._settled
        if settled is None or settled.stem != self._stem:
            return
        frames = [r for r in copy.deepcopy(self._stream).feed(chunk) if isinstance(r, TripFrame)]
        if not frames:
            return  # nothing complete in this chunk: the decision waits for the next one
        self._settled = None
        if self._start + frames[0].ms / 1000 - settled.last_engine >= CUT_AFTER_S:
            return
        trip = settled.trip
        assert trip.captures[-1] == settled.stem
        trip.done = False
        self._manifest(trip.captures[0], trip.t0).write_text(
            json.dumps({"session": trip.session_id, "done": False}), encoding="utf-8"
        )
        self._open = trip
        self._cutter = TripCutter(True, settled.last_engine, settled.last_ts)
        self._new_writer(trip)
        for earlier in trip.captures[:-1]:
            self._replay(earlier, trip)
        self._replay(settled.stem, trip, known)
        self._touched.append(trip.session_id)

    def flush(self) -> tuple[list[str], bool]:
        """Nothing else will arrive: the open trip ends right away."""
        with self._lock:
            self._settled = None
            self._stop_open_trip()
            return list(dict.fromkeys(self._touched)), self._decoded
