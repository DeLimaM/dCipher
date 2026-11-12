"""Le dossier des données : captures reçues (`captures.py`), trajets produits, empreintes, heure d'un trajet.

Utilisé par le service de réception du NAS et par l'import USB du laptop. Aucun chemin vers le bus.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, BinaryIO

from .. import __version__
from .archive import ArchiveStore
from .captures import IFACE, CaptureStore
from .decoder import Event
from .definitions import Definitions
from .frames import FrameRecorder
from .storage import RawFrame, RawLog, SessionDb, utc_iso
from .tripfile import TIME_ANCHOR, Trip, TripFormatError, TripTime, encode_trip, parse_trip

SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")


READ_CHUNK = 65536


# Liste fermée : ni -wal, ni -shm, ni fichier temporaire, et aucun chemin possible dans un nom.
SESSION_FILE = re.compile(r"\d{8}T\d{6}Z\.(?:redecode\.sqlite|sqlite|log|bin|dids\.json)")


REPLACEABLE_SUFFIX = ".redecode.sqlite"  # seul fichier qui peut changer (redecode --overwrite), le reste est immuable


STORED, SAME, CONFLICT, BAD_HASH, CUT = "stored", "same", "conflict", "bad_hash", "cut"


MAX_ANCHOR_AHEAD_SECONDS = 3600.0  # un début dans le futur : repère faux, on ne le croit pas


MAX_CLOCK_AGE_SECONDS = 2 * 365 * 86400.0  # compteur remis à zéro (batterie ?) : la date calculée serait absurde


CLOCK_RESET_SECONDS = 86400.0


# Heure réelle = décalage + minutes du compteur × 60. Valeur de départ tirée des captures du laptop ; le compteur
# dérive : chaque trajet bien daté le recale (TripStore.calibrate, docs/synchro.md).
CLOCK_SEED_OFFSET_S = 1465097376.7


ANCHOR, SAME_BOOT, VEHICLE_CLOCK, RECEPTION = "anchor", "same_boot", "vehicle_clock", "reception"


@dataclass(frozen=True)
class Stored:
    session_id: str
    decoded: bool
    duplicate: bool = False
    approximate_time: bool = False


def _atomic_bytes(path: Path, data: bytes) -> None:
    temp = path.with_name(f".{path.name}.tmp")
    with temp.open("wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    temp.replace(path)


def trip_start(trip: Trip, boot_id: int, uptime_ms: int, now: float, clock_offset: float | None = None) -> TripTime:
    """Heure de début, de la source la plus sûre à la moins sûre.

    Repère écrit dans le trajet, puis heure du serveur si la carte n'a pas redémarré depuis, puis compteur de
    minutes du véhicule (à la minute près). En dernier recours, l'heure de réception : seule la durée est sûre.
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


class TripStore:
    def __init__(self, root: Path, defs: Definitions, sessions: Path | None = None) -> None:
        self.root = root
        self.defs = defs
        self.sessions = sessions or root / "sessions"
        self.rejected = root / "rejected"
        self.index = root / "index"
        self.status = root / "status"
        for folder in (self.sessions, self.rejected, self.index, self.status):
            folder.mkdir(parents=True, exist_ok=True)
        self.captures = CaptureStore(root / "captures", self.sessions, defs, self._date, self._allocate, self._publish)
        self.captures.resume()
        self.archive = ArchiveStore(root / "archive")

    def _date(self, trip: Trip, boot_id: int, uptime_ms: int, now: float) -> TripTime:
        return trip_start(trip, boot_id, uptime_ms, now, self.clock_offset())

    def _allocate(self, start: float) -> str:
        return self._free_id(start)[0]

    def _publish(self, session_id: str, trip: Trip, time_info: TripTime) -> bool:
        """Un trajet que le découpage vient de fermer : l'original d'abord, le décodage se refait."""
        self.calibrate(trip, time_info)
        _atomic_bytes(self.sessions / f"{session_id}.bin", encode_trip(trip))
        try:
            self._decode(session_id, trip, time_info)
        except (sqlite3.Error, OSError, ValueError) as exc:
            print(f"ingest: décodage impossible de {session_id} : {exc}", flush=True)
            return False
        return True

    def _free_id(self, start: float) -> tuple[str, float]:
        """Une seconde de plus si l'identifiant est pris : deux trajets ne s'écrasent jamais."""
        while True:
            session_id = datetime.fromtimestamp(start, UTC).strftime("%Y%m%dT%H%M%SZ")
            taken = any((self.sessions / f"{session_id}{suffix}").exists() for suffix in (".bin", ".sqlite", ".log"))
            if not taken and session_id not in self.captures.session_ids():
                return session_id, start
            start += 1.0

    def clock_offset(self) -> float:
        try:
            return float(json.loads((self.status / "clock.json").read_text(encoding="utf-8"))["offset_s"])
        except (OSError, ValueError, KeyError, TypeError):
            return CLOCK_SEED_OFFSET_S

    def set_clock_offset(self, offset: float, minutes: int = 0) -> None:
        _atomic_bytes(self.status / "clock.json", json.dumps({"offset_s": offset, "minutes": minutes}).encode())

    def _stored_clock_minutes(self) -> int:
        try:
            return int(json.loads((self.status / "clock.json").read_text(encoding="utf-8"))["minutes"])
        except (OSError, ValueError, KeyError, TypeError):
            return 0

    def calibrate(self, trip: Trip, time_info: TripTime) -> None:
        """Recale le compteur sur un trajet bien daté. Un vieux trajet renvoyé ne doit pas faire reculer le calage."""
        reading = trip.clock_reading
        if reading is None or time_info.source not in (ANCHOR, SAME_BOOT):
            return
        offset = time_info.start + reading[0] / 1000 - reading[1] * 60
        if reading[1] >= self._stored_clock_minutes() or abs(offset - self.clock_offset()) > CLOCK_RESET_SECONDS:
            self.set_clock_offset(offset, reading[1])

    def _decode(self, session_id: str, trip: Trip, time_info: TripTime) -> None:
        start, approximate = time_info.start, time_info.approximate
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
            tool_version=f"{__version__} carte {trip.firmware}",
            started_utc=utc_iso(start),
        )
        raw = RawLog(base.with_suffix(".log"))
        recorder = FrameRecorder(self.defs, raw, db, IFACE)
        for frame in trip.frames:
            recorder.handle(RawFrame(start + frame.ms / 1000, IFACE, frame.can_id, False, False, frame.data))
        raw.close()
        extra = [Event(start + e.ms / 1000, e.kind, e.detail) for e in trip.events if e.kind != TIME_ANCHOR]
        if trip.truncated:
            extra.append(Event(start + trip.duration_s, "truncated_trip", "dernier enregistrement coupé"))
        if approximate:
            extra.append(Event(start, "time_approx", "la carte a redémarré depuis le trajet : heure approchée"))
        if time_info.source == VEHICLE_CLOCK:
            extra.append(Event(start, "time_vehicle_clock", "date tirée du compteur de minutes du véhicule"))
        recorder.add_events(extra)
        db.close(ended_utc=utc_iso(start + trip.duration_s))
        # Le tableau de bord lit sur un montage en lecture seule : plus de WAL sur un trajet terminé.
        with sqlite3.connect(temp) as conn:
            conn.execute("PRAGMA journal_mode=DELETE")
        conn.close()
        temp.replace(base.with_suffix(".sqlite"))

    def store(self, body: bytes, boot_id: int, uptime_ms: int, now: float | None = None, settle: bool = True) -> Stored:
        """Une capture entière. `settle` faux (service de réception) : le trajet ouvert attend une éventuelle suite."""
        digest = hashlib.sha256(body).hexdigest()
        marker = self.index / digest
        if marker.exists():  # accusé de réception perdu : la carte renvoie la même capture
            return Stored(marker.read_text(encoding="ascii").strip(), True, duplicate=True)
        now = time.time() if now is None else now
        try:
            trip = parse_trip(body)
            time_info = trip_start(trip, boot_id, uptime_ms, now, self.clock_offset())
            sessions, decoded = self.captures.finish(trip, body, time_info, now)
        except TripFormatError:
            _atomic_bytes(self.rejected / f"{digest}.bin", body)
            marker.write_text(f"rejected-{digest[:12]}\n", encoding="ascii")
            return Stored(f"rejected-{digest[:12]}", False)
        if settle:
            sessions, decoded = self.captures.flush()
        session_id = sessions[-1] if sessions else f"capture-{trip.boot_id}-{trip.session}"
        marker.write_text(f"{session_id}\n", encoding="ascii")
        return Stored(session_id, decoded, approximate_time=time_info.approximate)

    def list_files(self) -> list[dict[str, Any]]:
        """Inventaire pour la synchro : la taille suffit à comparer des fichiers qui ne changent plus."""
        files = []
        growing = self.captures.session_ids()  # un trajet ouvert change encore : il sera synchronisé une fois fermé
        with os.scandir(self.sessions) as entries:
            for entry in entries:
                if (
                    SESSION_FILE.fullmatch(entry.name)
                    and entry.is_file()
                    and entry.name.split(".", 1)[0] not in growing
                ):
                    info = entry.stat()
                    files.append({"name": entry.name, "size": info.st_size, "mtime_ns": info.st_mtime_ns})
        return sorted(files, key=lambda f: f["name"])

    def receive_file(self, name: str, stream: BinaryIO, length: int, sha256: str, mtime_ns: int) -> str:
        """Écrit un fichier de session sans le garder en mémoire ; rien n'apparaît avant d'être complet et vérifié."""
        fd, temp_name = tempfile.mkstemp(dir=self.sessions, prefix=f".{name}.", suffix=".tmp")
        temp = Path(temp_name)
        try:
            os.fchmod(fd, 0o660)
            digest = hashlib.sha256()
            with os.fdopen(fd, "wb") as fh:
                left = length
                while left:
                    chunk = stream.read(min(left, READ_CHUNK))
                    if not chunk:
                        return CUT
                    digest.update(chunk)
                    fh.write(chunk)
                    left -= len(chunk)
                fh.flush()
                os.fsync(fh.fileno())
            if digest.hexdigest() != sha256:
                return BAD_HASH
            target = self.sessions / name
            if target.exists() and not name.endswith(REPLACEABLE_SUFFIX):
                with target.open("rb") as existing:
                    same = hashlib.file_digest(existing, "sha256").hexdigest() == sha256
                if same:
                    self._remember_trip(name, sha256)
                return SAME if same else CONFLICT
            os.utime(temp, ns=(mtime_ns, mtime_ns))
            temp.replace(target)
            self._remember_trip(name, sha256)
            return STORED
        finally:
            temp.unlink(missing_ok=True)

    def _remember_trip(self, name: str, sha256: str) -> None:
        """Un trajet arrivé par le laptop : si la carte l'envoie aussi par son Wi-Fi, il ne doit pas être doublé."""
        marker = self.index / sha256
        if name.endswith(".bin") and not marker.exists():
            marker.write_text(f"{name.split('.', 1)[0]}\n", encoding="ascii")

    def known_trip(self, sha256: str) -> str | None:
        marker = self.index / sha256
        return marker.read_text(encoding="ascii").strip() if marker.exists() else None

    def save_status(self, status: dict[str, Any], now: float | None = None) -> None:
        stamped = {**status, "received": utc_iso(time.time() if now is None else now)}
        _atomic_bytes(self.status / "device.json", json.dumps(stamped, ensure_ascii=False, indent=1).encode())
