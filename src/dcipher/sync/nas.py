"""HTTP client of the NAS `ingest` service for sync: inventory, upload, download, all verified by SHA-256."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from ..core.tripstore import READ_CHUNK

INVENTORY_TIMEOUT = 10.0  # laptop off the network: known quickly
TRANSFER_TIMEOUT = 60.0
NETWORK_ERRORS = (OSError, http.client.HTTPException)


class SyncError(Exception):
    """A sync that cannot go on: the NAS refused or is unreachable, or the local settings are missing or unsafe."""

    pass


class Unreachable(SyncError):
    """The NAS cannot be reached."""

    pass


@dataclass(frozen=True)
class FileInfo:
    """Size and modification time of a session file."""

    size: int
    mtime_ns: int


class Nas:
    """The `ingest` service seen from the laptop: inventory, upload, download, verified by SHA-256."""

    def __init__(self, url: str, token: str) -> None:
        parts = urlsplit(url)
        self.host, self.port = parts.hostname or "", parts.port
        self.headers = {"Authorization": f"Bearer {token}"}

    def _connect(self, timeout: float) -> http.client.HTTPConnection:
        return http.client.HTTPConnection(self.host, self.port, timeout=timeout, blocksize=READ_CHUNK)

    def inventory(self) -> dict[str, FileInfo]:
        """Session files held by the NAS."""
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
        """None if the NAS has the file; otherwise the reason for the refusal. A network cut raises an exception."""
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
        """Does the NAS file of the same name start with the content of `path`? Checked by the NAS, no transfer."""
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
        """Fetches one file into `target`; an error message, or None."""
        temp, error = self.fetch(target)
        if temp is not None:
            install(temp, target)
        return error

    def fetch(self, target: Path) -> tuple[Path | None, str | None]:
        """The NAS file, verified, next to `target` under a temporary name: (path, None) or (None, reason)."""
        conn = self._connect(TRANSFER_TIMEOUT)
        try:
            conn.request("GET", f"/api/session-file/{target.name}", headers=self.headers)
            response = conn.getresponse()
            if response.status != 200:
                response.read()
                return None, f"HTTP {response.status}"
            return receive(response, target)
        finally:
            conn.close()


def receive(response: http.client.HTTPResponse, target: Path) -> tuple[Path | None, str | None]:
    """Writes the response body next to `target`: the temporary file, or an error message."""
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


def install(temp: Path, target: Path) -> None:
    """Puts the received file in place; old SQLite journals removed."""
    temp.replace(target)
    if target.suffix == ".sqlite":  # the journals of the old version are worthless now
        for suffix in ("-wal", "-shm"):
            target.with_name(target.name + suffix).unlink(missing_ok=True)
