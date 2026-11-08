"""Réception des trajets : ceux de la carte (`/api/trip`) et les fichiers de session du laptop (`/api/session-file`).

Pour la carte : garde le fichier reçu, puis produit `.log` et `.sqlite`. Pour le laptop (`sync.py`) : copie telle
quelle, écrite au fil de l'eau sur le disque. Derrière un jeton. Seul ce service écrit dans le dossier des trajets ;
le tableau de bord n'y a qu'un accès en lecture. Aucun chemin vers le bus : personne ne lui commande rien.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, BinaryIO, NamedTuple
from urllib.parse import parse_qs, urlsplit

from . import __version__
from .decoder import Event
from .definitions import Definitions
from .recorder import Recorder
from .storage import RawFrame, RawLog, SessionDb, utc_iso
from .tripfile import TIME_ANCHOR, Trip, TripFormatError, parse_trip

MAX_TRIP_BYTES = 32 * 1024 * 1024  # plus que le journal de la carte : au-delà, ce n'est pas un trajet
MAX_STATUS_BYTES = 8192
IFACE = "esp32"
SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")
READ_CHUNK = 65536
MAX_SESSION_FILE_BYTES = 8 * 1024**3  # bus entier : ~205 Mo/h, soit bien plus qu'une journée de conduite
# Liste fermée : ni -wal, ni -shm, ni fichier temporaire, et aucun chemin possible dans un nom.
SESSION_FILE = re.compile(r"\d{8}T\d{6}Z\.(?:redecode\.sqlite|sqlite|log|bin|dids\.json)")
SESSION_FILE_PATH = re.compile(r"/api/session-file/([^/]+)")
REPLACEABLE_SUFFIX = ".redecode.sqlite"  # seul fichier qui peut changer (redecode --overwrite), le reste est immuable
STORED, SAME, CONFLICT, BAD_HASH, CUT = "stored", "same", "conflict", "bad_hash", "cut"
MAX_ANCHOR_AHEAD_SECONDS = 3600.0  # un début dans le futur : repère faux, on ne le croit pas
MAX_CLOCK_AGE_SECONDS = 2 * 365 * 86400.0  # compteur remis à zéro (batterie ?) : la date calculée serait absurde
CLOCK_RESET_SECONDS = 86400.0
# Heure réelle = décalage + minutes du compteur × 60. Mesuré le 08/11 sur les captures du laptop ; il dérive
# (17 s gagnées en un jour le 08/11) : chaque trajet bien daté le recale (TripStore.calibrate).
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


class TripTime(NamedTuple):
    start: float
    approximate: bool
    source: str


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

    def _free_id(self, start: float) -> tuple[str, float]:
        """Une seconde de plus si l'identifiant est pris : deux trajets ne s'écrasent jamais."""
        while True:
            session_id = datetime.fromtimestamp(start, UTC).strftime("%Y%m%dT%H%M%SZ")
            if not (self.sessions / f"{session_id}.bin").exists():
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
        recorder = Recorder(self.defs, raw, db, IFACE)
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

    def store(self, body: bytes, boot_id: int, uptime_ms: int, now: float | None = None) -> Stored:
        digest = hashlib.sha256(body).hexdigest()
        marker = self.index / digest
        if marker.exists():  # accusé de réception perdu : la carte renvoie le même trajet
            return Stored(marker.read_text(encoding="ascii").strip(), True, duplicate=True)
        try:
            trip = parse_trip(body)
        except TripFormatError:
            _atomic_bytes(self.rejected / f"{digest}.bin", body)
            marker.write_text(f"rejected-{digest[:12]}\n", encoding="ascii")
            return Stored(f"rejected-{digest[:12]}", False)
        time_info = trip_start(trip, boot_id, uptime_ms, time.time() if now is None else now, self.clock_offset())
        self.calibrate(trip, time_info)
        session_id, start = self._free_id(time_info.start)
        time_info = time_info._replace(start=start)
        _atomic_bytes(self.sessions / f"{session_id}.bin", body)  # l'original d'abord : le décodage se refait
        decoded = True
        try:
            self._decode(session_id, trip, time_info)
        except (sqlite3.Error, OSError, ValueError) as exc:
            decoded = False
            print(f"ingest: décodage impossible de {session_id} : {exc}", flush=True)
        marker.write_text(f"{session_id}\n", encoding="ascii")
        return Stored(session_id, decoded, approximate_time=time_info.approximate)

    def list_files(self) -> list[dict[str, Any]]:
        """Inventaire pour la synchro : la taille suffit à comparer des fichiers qui ne changent plus."""
        files = []
        with os.scandir(self.sessions) as entries:
            for entry in entries:
                if SESSION_FILE.fullmatch(entry.name) and entry.is_file():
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


def make_handler(store: TripStore, token: str) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "ecu-ingest"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _json(self, value: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
            body = json.dumps(value).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _refuse(self, status: HTTPStatus, error: str) -> None:
            self.close_connection = True  # le corps éventuel n'est pas lu : la connexion n'est pas réutilisable
            self._json({"error": error}, status)

        def _authorized(self) -> bool:
            given = self.headers.get("Authorization", "")
            return hmac.compare_digest(given.encode(), f"Bearer {token}".encode())

        def _length(self, limit: int) -> int | None:
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                self._refuse(HTTPStatus.LENGTH_REQUIRED, "taille requise")
                return None
            if not 0 < length <= limit:
                self._refuse(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "taille refusée")
                return None
            return length

        def _body(self, length: int) -> bytes | None:
            chunks, left = [], length
            while left:
                chunk = self.rfile.read(min(left, READ_CHUNK))
                if not chunk:
                    self.close_connection = True
                    return None
                chunks.append(chunk)
                left -= len(chunk)
            return b"".join(chunks)

        def _send_session_file(self, name: str) -> None:
            path = store.sessions / name
            if not SESSION_FILE.fullmatch(name):
                self._refuse(HTTPStatus.BAD_REQUEST, "nom refusé")
                return
            if not path.is_file():
                self._refuse(HTTPStatus.NOT_FOUND, "introuvable")
                return
            with path.open("rb") as fh:
                info = os.fstat(fh.fileno())
                digest = hashlib.file_digest(fh, "sha256").hexdigest()
                fh.seek(0)
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(info.st_size))
                self.send_header("X-Content-SHA256", digest)
                self.send_header("X-Mtime-Ns", str(info.st_mtime_ns))
                self.end_headers()
                try:
                    shutil.copyfileobj(fh, self.wfile, READ_CHUNK)
                except (BrokenPipeError, ConnectionResetError):
                    self.close_connection = True  # le laptop a coupé : il recommencera

        def do_GET(self) -> None:
            path = urlsplit(self.path).path
            if path == "/api/health":
                # L'horloge de la carte vient d'ici ; le laptop y reprend le calage du compteur du véhicule.
                self._json({"ok": True, "now_ms": int(time.time() * 1000), "clock_offset_s": store.clock_offset()})
                return
            file_match = SESSION_FILE_PATH.fullmatch(path)
            if path not in ("/api/sessions", "/api/trip-status") and file_match is None:
                self._refuse(HTTPStatus.NOT_FOUND, "introuvable")
            elif not self._authorized():
                self._refuse(HTTPStatus.UNAUTHORIZED, "jeton refusé")
            elif file_match is not None:
                self._send_session_file(file_match.group(1))
            elif path == "/api/trip-status":
                self._trip_status(parse_qs(urlsplit(self.path).query).get("sha256", [""])[0])
            else:
                self._json({"files": store.list_files()})

        def _trip_status(self, sha: str) -> None:
            if not SHA256_HEX.match(sha):
                self._refuse(HTTPStatus.BAD_REQUEST, "sha256 requis")
            else:
                # Un fichier illisible mis de côté n'est pas un trajet détenu : la carte doit le garder.
                session = store.known_trip(sha)
                known = session is not None and not session.startswith("rejected-")
                self._json({"known": known, "session": session if known else None})

        def _put_session_file(self, name: str, query: dict[str, list[str]]) -> None:
            sha = query.get("sha256", [""])[0]
            try:
                mtime_ns = int(query.get("mtime_ns", [""])[0])
            except ValueError:
                self._refuse(HTTPStatus.BAD_REQUEST, "mtime_ns requis")
                return
            if not SESSION_FILE.fullmatch(name) or not SHA256_HEX.match(sha) or mtime_ns < 0:
                self._refuse(HTTPStatus.BAD_REQUEST, "nom, sha256 ou mtime_ns refusé")
                return
            length = self._length(MAX_SESSION_FILE_BYTES)
            if length is None:
                return
            outcome = store.receive_file(name, self.rfile, length, sha, mtime_ns)
            print(f"ingest: {name} {length} octets : {outcome}", flush=True)
            if outcome == CUT:
                self.close_connection = True  # coupure pendant l'envoi : rien de gardé, le laptop recommencera
            elif outcome == BAD_HASH:
                self._json({"error": "empreinte fausse"}, HTTPStatus.UNPROCESSABLE_ENTITY)
            elif outcome == CONFLICT:
                self._json({"error": "fichier différent déjà présent"}, HTTPStatus.CONFLICT)
            else:
                self._json({"sha256": sha, "outcome": outcome})

        def do_PUT(self) -> None:
            url = urlsplit(self.path)
            file_match = SESSION_FILE_PATH.fullmatch(url.path)
            if url.path != "/api/trip" and file_match is None:
                self._refuse(HTTPStatus.NOT_FOUND, "introuvable")
                return
            if not self._authorized():
                self._refuse(HTTPStatus.UNAUTHORIZED, "jeton refusé")
                return
            query = parse_qs(url.query)
            if file_match is not None:
                self._put_session_file(file_match.group(1), query)
                return
            sha = query.get("sha256", [""])[0]
            try:
                boot_id = int(query.get("boot", [""])[0])
                uptime_ms = int(query.get("uptime_ms", [""])[0])
            except ValueError:
                self._refuse(HTTPStatus.BAD_REQUEST, "boot et uptime_ms requis")
                return
            if not SHA256_HEX.match(sha):
                self._refuse(HTTPStatus.BAD_REQUEST, "sha256 requis")
                return
            length = self._length(MAX_TRIP_BYTES)
            if length is None:
                return
            body = self._body(length)
            if body is None:
                return  # coupure pendant l'envoi : rien de gardé, la carte recommencera
            if hashlib.sha256(body).hexdigest() != sha:
                self._json({"error": "empreinte fausse"}, HTTPStatus.UNPROCESSABLE_ENTITY)
                return
            stored = store.store(body, boot_id, uptime_ms)
            print(f"ingest: {stored.session_id} {length} octets décodé={stored.decoded}", flush=True)
            # La carte n'efface son exemplaire qu'à la vue de cette empreinte.
            self._json(
                {
                    "sha256": sha,
                    "session": stored.session_id,
                    "decoded": stored.decoded,
                    "duplicate": stored.duplicate,
                    "approximate_time": stored.approximate_time,
                }
            )

        def do_POST(self) -> None:
            if urlsplit(self.path).path != "/api/device":
                self._refuse(HTTPStatus.NOT_FOUND, "introuvable")
                return
            if not self._authorized():
                self._refuse(HTTPStatus.UNAUTHORIZED, "jeton refusé")
                return
            length = self._length(MAX_STATUS_BYTES)
            if length is None:
                return
            body = self._body(length)
            if body is None:
                return
            try:
                status = json.loads(body)
            except ValueError:
                status = None
            if not isinstance(status, dict):
                self._json({"error": "JSON attendu"}, HTTPStatus.BAD_REQUEST)
                return
            store.save_status(status)
            self._json({"ok": True})

    return Handler


def make_ingest_server(store: TripStore, token: str, host: str, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(store, token))
    server.daemon_threads = True
    return server
