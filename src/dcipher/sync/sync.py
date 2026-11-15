"""Synchro des trajets entre cet ordinateur et le NAS, par `ingest` : chaque côté reçoit ce qui lui manque.

Un trajet terminé ne change plus, et son nom vient de sa date : copier ce qui manque ne peut pas créer de conflit.
Aucune suppression n'est propagée. Les fichiers `.redecode.sqlite` peuvent changer : le plus récent gagne. Un trajet
de la carte peut aussi être complété par le NAS après que le laptop l'a tiré (carte qui reprend l'envoi) : le laptop
prend la version du NAS si le NAS confirme que son `.bin` et son `.log` prolongent les siens octet pour octet.
"""

from __future__ import annotations

import fcntl
import hashlib
import http.client
import json
import os
import sqlite3
import stat
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, urlsplit

from ..core.tripstore import READ_CHUNK, REPLACEABLE_SUFFIX, SESSION_FILE

DEFAULT_ENV = Path.home() / ".config" / "voiture-ecu" / "board.env"
BOTH, PUSH, PULL = "both", "push", "pull"
BUSY_SECONDS = 600.0  # session sans fin notée mais sans écriture depuis ce délai : interrompue, on peut l'envoyer
INVENTORY_TIMEOUT = 10.0  # laptop hors réseau : on le sait vite
TRANSFER_TIMEOUT = 60.0
FILE_ORDER = (
    "bin",
    "log",
    "dids.json",
    "sqlite",
    "redecode.sqlite",
)  # la base en dernier : elle fait apparaître le trajet
GROWING = ("bin", "log")  # ce qu'un trajet complété par le NAS prolonge ; sa base, elle, est refaite
NETWORK_ERRORS = (OSError, http.client.HTTPException)


class SyncError(Exception):
    pass


class Unreachable(SyncError):
    pass


class SyncBusy(SyncError):
    pass


@dataclass(frozen=True)
class SyncConfig:
    url: str
    token: str


@dataclass(frozen=True)
class FileInfo:
    size: int
    mtime_ns: int


@dataclass
class SyncPlan:
    push: list[str] = field(default_factory=list)
    pull: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    completed: dict[str, list[str]] = field(default_factory=dict)  # trajet plus long sur le NAS : fichiers à reprendre


@dataclass
class SyncReport:
    pushed: int = 0
    pulled: int = 0
    busy: int = 0
    conflicts: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.conflicts and not self.errors


def load_sync_config(path: Path) -> SyncConfig:
    """Lit `SYNC_URL` (repli : `INGEST_URL`) et le jeton dans le fichier de secrets, qui reste hors de Nextcloud."""
    try:
        if path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
            raise SyncError(f"{path} is readable by others: chmod 600 {path}")
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError as exc:
        raise SyncError(f"{path} not found") from exc
    values = dict(line.strip().split("=", 1) for line in lines if "=" in line and not line.strip().startswith("#"))
    url = values.get("SYNC_URL") or values.get("INGEST_URL", "")
    token = values.get("INGEST_TOKEN", "")
    if not url.startswith("http://") or not token:
        raise SyncError(f"{path}: SYNC_URL (http://…) and INGEST_TOKEN are required")
    return SyncConfig(url.rstrip("/"), token)


# --------------------------------------------------------- côté local ----


def _db_ended(path: Path) -> bool:
    try:
        with closing(sqlite3.connect(f"file:{quote(str(path))}?mode=ro", uri=True, timeout=2.0)) as db:
            row = db.execute("SELECT ended_utc FROM session").fetchone()
    except sqlite3.Error:
        return False
    return bool(row and row[0])


def _checkpoint(path: Path) -> bool:
    try:
        with closing(sqlite3.connect(path, timeout=2.0)) as db:
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    except sqlite3.Error:
        return False
    return True


def _db_ready(path: Path, now: float, apply: bool) -> bool:
    """Base complète ? Une session coupée net n'a pas de fin notée et garde son journal : vidé une fois inactive."""
    wal = path.with_name(path.name + "-wal")
    wal_info = wal.stat() if wal.exists() else None
    if (wal_info is None or wal_info.st_size == 0) and _db_ended(path):
        return True
    written = max(path.stat().st_mtime, wal_info.st_mtime if wal_info else 0.0)
    if now - written < BUSY_SECONDS:
        return False
    if wal_info is not None and wal_info.st_size and apply:
        return _checkpoint(path)
    return True


def _file_ready(folder: Path, name: str, present: set[str], now: float, apply: bool) -> bool:
    stem, kind = name.split(".", 1)
    if kind in ("sqlite", "redecode.sqlite"):
        return _db_ready(folder / name, now, apply)
    if kind == "log":
        if f"{stem}.sqlite" in present:  # le brut est complet quand sa base l'est
            return _db_ready(folder / f"{stem}.sqlite", now, apply)
        return now - (folder / name).stat().st_mtime >= BUSY_SECONDS
    return True


def local_inventory(folder: Path, now: float, apply: bool) -> tuple[dict[str, FileInfo], set[str]]:
    """Fichiers prêts à être comparés, et ceux d'une session encore en cours d'écriture."""
    with os.scandir(folder) as entries:
        present = {e.name for e in entries if SESSION_FILE.fullmatch(e.name) and e.is_file()}
    files: dict[str, FileInfo] = {}
    busy: set[str] = set()
    for name in present:
        if _file_ready(folder, name, present, now, apply):
            info = (folder / name).stat()  # après l'éventuel vidage du journal : la taille a pu changer
            files[name] = FileInfo(info.st_size, info.st_mtime_ns)
        else:
            busy.add(name)
    return files, busy


def _sort_key(name: str) -> tuple[str, int]:
    stem, kind = name.split(".", 1)
    return stem, FILE_ORDER.index(kind)


def _newer_wins(name: str, local: FileInfo, remote: FileInfo, plan: SyncPlan) -> None:
    local_s, remote_s = local.mtime_ns // 1_000_000_000, remote.mtime_ns // 1_000_000_000
    if local_s > remote_s:
        plan.push.append(name)
    elif remote_s > local_s:
        plan.pull.append(name)


def make_plan(local: dict[str, FileInfo], remote: dict[str, FileInfo], busy: set[str]) -> SyncPlan:
    plan = SyncPlan()
    for name in sorted(set(local) | set(remote) - busy, key=_sort_key):
        here, there = local.get(name), remote.get(name)
        if there is None:
            plan.push.append(name)
        elif here is None:
            plan.pull.append(name)
        elif name.endswith(REPLACEABLE_SUFFIX):  # une base garde souvent la même taille : la date seule tranche
            _newer_wins(name, here, there, plan)
        elif here.size != there.size:
            plan.conflicts.append(name)
    _completed_on_nas(plan, local, remote, busy)
    return plan


def _completed_on_nas(plan: SyncPlan, local: dict[str, FileInfo], remote: dict[str, FileInfo], busy: set[str]) -> None:
    """Conflits qui ne sont peut-être qu'un trajet complété par le NAS : `.bin` ou `.log` plus long là-bas, aucun
    plus long ici, rien d'autre de différent. Candidats seulement : le NAS doit confirmer le prolongement."""
    for stem in sorted({name.split(".", 1)[0] for name in plan.conflicts}):
        mine = [name for name in plan.conflicts if name.split(".", 1)[0] == stem]
        growing = [f"{stem}.{kind}" for kind in GROWING if f"{stem}.{kind}" in local and f"{stem}.{kind}" in remote]
        sizes = [(local[name].size, remote[name].size) for name in growing]
        base = f"{stem}.sqlite"
        names = growing + ([base] if base in local and base in remote else [])
        if (
            f"{stem}.bin" not in growing  # seul un trajet de la carte est complété par le NAS
            or any(name.split(".", 1)[0] == stem for name in busy)
            or any(here > there for here, there in sizes)
            or all(here == there for here, there in sizes)
            or any(name not in names for name in mine)
        ):
            continue
        plan.completed[stem] = names
        plan.conflicts = [name for name in plan.conflicts if name not in mine]


@contextmanager
def _exclusive(folder: Path) -> Iterator[None]:
    """Le timer et la fin d'un enregistrement peuvent se croiser."""
    with (folder / ".sync.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise SyncBusy from exc
        yield


# ------------------------------------------------------------- réseau ----


class Nas:
    def __init__(self, config: SyncConfig) -> None:
        parts = urlsplit(config.url)
        self.host, self.port = parts.hostname or "", parts.port
        self.headers = {"Authorization": f"Bearer {config.token}"}

    def _connect(self, timeout: float) -> http.client.HTTPConnection:
        return http.client.HTTPConnection(self.host, self.port, timeout=timeout, blocksize=READ_CHUNK)

    def inventory(self) -> dict[str, FileInfo]:
        conn = self._connect(INVENTORY_TIMEOUT)
        try:
            conn.request("GET", "/api/sessions", headers=self.headers)
            response = conn.getresponse()
            body = response.read()
        except NETWORK_ERRORS as exc:
            raise Unreachable(str(exc)) from exc
        finally:
            conn.close()
        if response.status != 200:
            raise SyncError(f"NAS refused the inventory (HTTP {response.status})")
        try:
            return {f["name"]: FileInfo(int(f["size"]), int(f["mtime_ns"])) for f in json.loads(body)["files"]}
        except (ValueError, KeyError, TypeError) as exc:
            raise SyncError(f"invalid inventory from the NAS: {exc}") from exc

    def upload(self, path: Path) -> str | None:
        """None si le NAS a le fichier ; sinon la raison du refus. Une coupure réseau remonte en exception."""
        conn = self._connect(TRANSFER_TIMEOUT)
        try:
            with path.open("rb") as fh:
                info = os.fstat(fh.fileno())
                digest = hashlib.file_digest(fh, "sha256").hexdigest()
                fh.seek(0)
                query = f"sha256={digest}&mtime_ns={info.st_mtime_ns}"
                headers = {**self.headers, "Content-Length": str(info.st_size)}
                conn.request("PUT", f"/api/session-file/{path.name}?{query}", body=fh, headers=headers)
            response = conn.getresponse()
            response.read()
        finally:
            conn.close()
        return None if response.status == 200 else f"HTTP {response.status}"

    def extends(self, path: Path) -> bool:
        """Le fichier du NAS du même nom commence-t-il par le contenu de `path` ? Vérifié par le NAS, sans transfert."""
        with path.open("rb") as fh:
            size = os.fstat(fh.fileno()).st_size
            digest = hashlib.file_digest(fh, "sha256").hexdigest()
        conn = self._connect(TRANSFER_TIMEOUT)
        try:
            query = f"prefix_size={size}&prefix_sha256={digest}"
            conn.request("HEAD", f"/api/session-file/{path.name}?{query}", headers=self.headers)
            response = conn.getresponse()
            response.read()
        finally:
            conn.close()
        return response.status == 200

    def download(self, target: Path) -> str | None:
        temp, error = self.fetch(target)
        if temp is not None:
            _install(temp, target)
        return error

    def fetch(self, target: Path) -> tuple[Path | None, str | None]:
        """Le fichier du NAS, vérifié, à côté de `target` sous un nom temporaire : (chemin, None) ou (None, raison)."""
        conn = self._connect(TRANSFER_TIMEOUT)
        try:
            conn.request("GET", f"/api/session-file/{target.name}", headers=self.headers)
            response = conn.getresponse()
            if response.status != 200:
                response.read()
                return None, f"HTTP {response.status}"
            return _receive(response, target)
        finally:
            conn.close()


def _receive(response: http.client.HTTPResponse, target: Path) -> tuple[Path | None, str | None]:
    fd, temp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    temp = Path(temp_name)
    try:
        os.fchmod(fd, 0o644)
        digest = hashlib.sha256()
        with os.fdopen(fd, "wb") as fh:
            while chunk := response.read(READ_CHUNK):
                digest.update(chunk)
                fh.write(chunk)
        if digest.hexdigest() != response.getheader("X-Content-SHA256"):
            temp.unlink()
            return None, "checksum mismatch"
        mtime_ns = int(response.getheader("X-Mtime-Ns", "0"))
        os.utime(temp, ns=(mtime_ns, mtime_ns))
        return temp, None
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def _install(temp: Path, target: Path) -> None:
    temp.replace(target)
    if target.suffix == ".sqlite":  # les journaux de l'ancienne version ne valent plus rien
        for suffix in ("-wal", "-shm"):
            target.with_name(target.name + suffix).unlink(missing_ok=True)


# ------------------------------------------------------------ ensemble ----


def _transfer(
    names: list[str], verb: str, sizes: dict[str, FileInfo], action: Callable[[str], str | None], dry_run: bool
) -> tuple[int, list[str]]:
    done, errors = 0, []
    for name in names:
        size = sizes[name].size / 1_000_000
        print(f"{verb} {name} ({size:.1f} MB)" if not dry_run else f"would {verb} {name} ({size:.1f} MB)", flush=True)
        error = None if dry_run else action(name)
        if error is None:
            done += 1
        else:
            errors.append(f"{name}: {error}")
            print(f"  failed: {error}", flush=True)
    return done, errors


def _take_completed(
    nas: Nas, folder: Path, plan: SyncPlan, sizes: tuple[dict[str, FileInfo], dict[str, FileInfo]], dry_run: bool
) -> tuple[int, list[str], list[str]]:
    """Les trajets complétés par le NAS, chacun en entier ou pas du tout : (fichiers repris, erreurs, conflits)."""
    local, remote = sizes
    taken, errors, conflicts = 0, [], []
    for stem, names in plan.completed.items():
        if not all(nas.extends(folder / name) for name in names if not name.endswith(".sqlite")):
            conflicts += [name for name in names if local[name].size != remote[name].size]
            continue
        print(f"{'would take' if dry_run else 'take'} {stem}: completed on the NAS since it was pulled", flush=True)
        if dry_run:
            taken += len(names)
            continue
        fetched: dict[str, Path] = {}
        try:
            for name in names:
                temp, error = nas.fetch(folder / name)
                if temp is None:
                    errors.append(f"{name}: {error}")
                    print(f"  failed: {error}", flush=True)
                    break
                fetched[name] = temp
            else:
                for name, temp in fetched.items():
                    _install(temp, folder / name)
                taken += len(names)
        finally:
            for temp in fetched.values():
                temp.unlink(missing_ok=True)
    return taken, errors, conflicts


def run_sync(
    config: SyncConfig, folder: Path, direction: str = BOTH, *, dry_run: bool = False, now: float | None = None
) -> SyncReport:
    folder.mkdir(parents=True, exist_ok=True)
    nas = Nas(config)
    with _exclusive(folder):
        remote = nas.inventory()
        local, busy = local_inventory(folder, time.time() if now is None else now, apply=not dry_run)
        plan = make_plan(local, remote, busy)
        report = SyncReport(busy=len(busy), conflicts=plan.conflicts)
        try:
            if direction != PULL:
                report.pushed, errors = _transfer(plan.push, "push", local, lambda n: nas.upload(folder / n), dry_run)
                report.errors += errors
            if direction != PUSH:
                report.pulled, errors = _transfer(
                    plan.pull, "pull", remote, lambda n: nas.download(folder / n), dry_run
                )
                report.errors += errors
                taken, errors, conflicts = _take_completed(nas, folder, plan, (local, remote), dry_run)
                report.pulled += taken
                report.errors += errors
                report.conflicts += conflicts
        except NETWORK_ERRORS as exc:
            raise Unreachable(str(exc)) from exc
    for name in report.conflicts:
        print(f"conflict, left untouched: {name} differs between this computer and the NAS", flush=True)
    print(
        f"sync: {report.pushed} pushed, {report.pulled} pulled, {report.busy} in progress, "
        f"{len(report.conflicts)} conflicts, {len(report.errors)} errors",
        flush=True,
    )
    return report
