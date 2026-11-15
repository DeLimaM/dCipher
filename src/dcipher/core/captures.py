"""Captures reçues de la carte, et trajets qu'on en tire.

Une capture est ce que la carte a enregistré sans interruption ; elle arrive par morceaux (`append`) ou entière, ou
les deux (`finish` n'ajoute que ce qui manque). Le fichier reçu est la seule référence : sa taille est l'offset
confirmé à la carte, et il n'est jamais effacé. `TripCutter` décide des trajets au fil de l'eau. Un trajet ouvert se
remplit en direct ; à sa fin, il est reconstruit depuis les captures, sans les minutes passées moteur coupé.

L'archive du bus entier (`archive.py`) écrit elle-même ses captures : `received` ne fait que les découper et les
décoder, à partir de `data_dir`. Les captures se lisent par blocs : la mémoire ne dépend pas de leur taille.
Aucun chemin vers le bus.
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


MAX_CAPTURE_BYTES = 32 * 1024 * 1024  # plus que le journal de la carte


SETTLE_SECONDS = 150.0  # plus rien reçu depuis ce délai : le moteur est coupé depuis plus de 2 min, trajet fini


# Carte redémarrée moteur tournant : sa capture suivante commence ~4 s après le dernier enregistrement de la précédente
# (démarrage, puis bus rouvert).
CHAIN_GAP_S = 4.0


# Écart admis entre l'heure enchaînée et le compteur de minutes du véhicule : résolution d'une minute, plus la dérive
# du calage. Au-delà, la carte est restée éteinte plus longtemps qu'un redémarrage : pas d'enchaînement.
CHAIN_TOLERANCE_S = 90.0


# Une capture est datée sur son premier morceau reçu, où son repère d'heure manque souvent (écrit quand la carte reçoit
# l'heure, plus loin). Le trajet publié la redate sur ce repère, s'il n'est pas plus loin que ceci de l'heure qui a
# servi au découpage.
REDATE_MAX_S = 90.0


class LiveResult(NamedTuple):
    offset: int
    session_id: str | None
    accepted: bool


Date = Callable[[Trip, int, int, float], TripTime]
Allocate = Callable[[float], str]
# Trajet reconstruit dans un fichier temporaire de `sessions` : identifiant, fichier, dernière capture coupée, heure.
Publish = Callable[[str, Path, bool, TripTime], bool]


@dataclass
class _OpenTrip:
    session_id: str
    t0: float
    source: str
    approximate: bool
    captures: list[str] = field(default_factory=list)
    done: bool = False  # déjà publié : rejoué après un redémarrage, rien à refaire
    recorder: FrameRecorder | None = None
    raw: RawLog | None = None
    db: SessionDb | None = None


@dataclass
class _Settled:
    """Trajet fermé faute de réception : si la même capture reprend avant la fin du moteur, il continue."""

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
        """`data_dir` : où sont les captures, si un autre les écrit. `cut` faux : captures gardées, aucun trajet."""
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

    # ------------------------------------------------------------------ fichiers ----

    def _data(self, stem: str) -> Path:
        return self.data_dir / f"{stem}.bin"

    def _meta_path(self, stem: str) -> Path:
        return self.folder / f"{stem}.json"

    def _manifest(self, stem: str, t0: float) -> Path:
        """Par capture de départ et heure : le même trajet rejoué retombe dessus, deux trajets distincts jamais."""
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

    # ------------------------------------------------------------------ trajets ----

    def _new_writer(self, trip: _OpenTrip) -> None:
        base = self.sessions / trip.session_id
        # Reprise : la session se refait depuis les captures, une base à moitié écrite ne se continue pas.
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
        if path.exists():  # rejeu après un redémarrage : même identifiant, et rien à refaire s'il est publié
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
        """Début de chaque capture du trajet pour le fichier publié, et sa source.

        Le repère d'heure de la capture s'il est arrivé après sa datation ; une capture enchaînée suit le décalage de
        la précédente. Les métadonnées gardent l'heure du découpage : un trajet rejoué retombe sur ses manifestes.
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
        """Le trajet retrouvé dans ses captures, du premier régime au dernier plus un rien.

        Les bornes se lisent à l'heure du découpage, les enregistrements s'écrivent à l'heure redatée (`_redated`) ;
        une capture qui chevaucherait la précédente est repoussée à sa suite. Rend la fin coupée ou non, et l'heure du
        trajet publié.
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
            truncated = reader.truncated and not ends_inside  # coupée après la fin du trajet : sans effet sur lui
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
        if when.approximate:  # date incertaine : impossible de savoir si elle prolonge le trajet ouvert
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
        """Capture d'un autre démarrage de la carte, datée par le seul compteur de minutes : plutôt à la suite de la
        capture précédente de l'archive, si le compteur le confirme.

        La carte qui redémarre en route envoie souvent sa capture après un autre redémarrage, donc sans heure exacte ;
        à la minute près, elle chevaucherait ou laisserait un trou avec ses voisines, et le trajet serait coupé.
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
        """Après un redémarrage du service : l'état se recalcule depuis la dernière capture."""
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
                # Publié par settle() avant le redémarrage, capture pas finie : la suite doit pouvoir le recoller.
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
        """Les enregistrements d'une capture (ses `limit` premiers octets) réécrits dans le trajet ouvert."""
        meta = self._meta(stem)
        assert meta is not None
        start = float(meta["start"])
        for record in TripReader(self._data(stem), limit):
            ts = start + record.ms / 1000
            if ts >= trip.t0:
                self._write(record, ts)

    def session_ids(self) -> set[str]:
        """Le trajet en cours de réception, à tenir à l'écart de la synchro : il changera encore."""
        trip = self._open
        return {trip.session_id} if trip is not None and not trip.done else set()

    def _session(self) -> str | None:
        return self._open.session_id if self._open is not None else None

    def append(
        self, boot: int, session: int, offset: int, chunk: bytes, uptime_ms: int, now: float | None = None
    ) -> LiveResult:
        """Ajoute un morceau. Refusé si la carte n'est pas à l'offset du NAS : la réponse lui dit où reprendre."""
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
            # D'abord sur le disque : un trajet qui finit dans ce morceau se reconstruit depuis la capture.
            with self._data(stem).open("ab") as fh:
                fh.write(chunk)
            if stem == self._stem:
                try:
                    self._continue_settled(chunk, current)
                    self._ingest(chunk)
                except TripFormatError:
                    os.truncate(self._data(stem), current)  # la capture ne contient que du valide : la reprise le relit
                    self._broken.add(stem)
                    raise
            self._last_received = now
            return LiveResult(current + len(chunk), self._session(), True)

    def received(
        self, stem: str, offset: int, chunk: bytes, boot: int, uptime_ms: int, now: float | None = None
    ) -> None:
        """Morceau d'une capture déjà écrit dans `data_dir` par l'archive, à partir de `offset` : découpé et décodé.

        L'archive a déjà accusé réception : une capture illisible est seulement écartée du découpage.
        """
        now = time.time() if now is None else now
        with self._lock:
            if stem in self._broken:
                return
            try:
                if self._meta(stem) is None:
                    if offset:
                        raise TripFormatError("capture sans son début")
                    first = parse_trip(chunk)  # tout le morceau : un repère d'heure y est peut-être déjà
                    self._begin(stem, first, self._chained(first, self.date(first, boot, uptime_ms, now)))
                if stem == self._stem:
                    self._continue_settled(chunk, offset)
                    self._ingest(chunk)
            except TripFormatError as exc:
                self._broken.add(stem)
                print(f"ingest: capture {stem} écartée du découpage : {exc}", flush=True)
            self._last_received = now

    def finish(self, trip: Trip, body: bytes, when: TripTime, now: float) -> tuple[list[str], bool]:
        """La capture entière, empreinte vérifiée : n'ajoute que la fin qui n'était pas arrivée en direct."""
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
        """À appeler régulièrement : la carte peut avoir perdu le courant sans rien dire."""
        now = time.time() if now is None else now
        with self._lock:
            if self._open is not None and now - self._last_received >= SETTLE_SECONDS:
                trip, stem, cutter = self._open, self._stem, self._cutter
                self._stop_open_trip()
                assert stem is not None
                self._settled = _Settled(trip, stem, cutter.last_engine, cutter.last_ts)

    def _continue_settled(self, chunk: bytes, known: int) -> None:
        """Le direct a seulement pris du retard : la suite de la capture prolonge le trajet fermé par settle().

        Décidé sur l'heure des données, comme le découpage : si le premier enregistrement du morceau tombe moins de
        CUT_AFTER_S après le dernier régime, le trajet est rouvert sous le même identifiant et réécrit depuis ses
        captures, jusqu'au morceau qui arrive (`known` octets de la capture en cours).
        """
        settled = self._settled
        if settled is None or settled.stem != self._stem:
            return
        frames = [r for r in copy.deepcopy(self._stream).feed(chunk) if isinstance(r, TripFrame)]
        if not frames:
            return  # rien d'entier dans ce morceau : la décision attend le suivant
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
        """Rien d'autre n'arrivera : le trajet ouvert se termine tout de suite."""
        with self._lock:
            self._settled = None
            self._stop_open_trip()
            return list(dict.fromkeys(self._touched)), self._decoded
