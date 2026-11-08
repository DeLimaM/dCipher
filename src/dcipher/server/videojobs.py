"""Vidéos d'un trajet sur le NAS : validation de la demande, file d'attente (une à la fois), cache borné.

Le rendu tourne dans un processus à part (`videorender`) : il ne ralentit pas le tableau de bord, s'annule en le tuant,
et son plantage reste isolé. Rien ici n'importe cairo : un tableau de bord sans vidéo n'en a pas besoin.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import queue
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ..viewer.videoapi import VideoBusy, VideoError

FPS = 30
SPEEDS = (1, 2, 4, 8, 16, 32)
WINDOWS = (60, 120, 300)
QUALITIES = {1080: (1920, 1080, 5_000_000), 720: (1280, 720, 3_000_000)}
MAX_VIDEO_BYTES = 1.5e9
MAX_UTC_OFFSET_MIN = 14 * 60
SECTION_TOLERANCE_S = 0.5
MAX_PENDING = 8
DEFAULT_CACHE_GB = 8.0
DEFAULT_CACHE_DAYS = 30.0
DEFAULT_DEVICE = "/dev/dri/renderD128"
RENDER_VERSION = 3  # à incrémenter quand le dessin change : les vidéos en cache ne correspondent plus
PRUNE_EVERY_SECONDS = 3600.0
ERROR_TAIL_CHARS = 800
ACTIVE = ("queued", "rendering")


@dataclass(frozen=True)
class VideoOptions:
    session: str
    start: float
    end: float
    speed: int
    quality: int
    window: int
    utc_offset_min: int
    section: bool


def _choice(body: dict[str, Any], key: str, allowed: Any) -> int:
    value = body.get(key)
    if isinstance(value, bool) or not isinstance(value, int) or value not in allowed:
        raise VideoError(f"invalid {key}")
    return value


def _number(body: dict[str, Any], key: str) -> float:
    value = body.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        raise VideoError(f"invalid {key}")
    return float(value)


def parse_options(body: dict[str, Any], info: dict[str, Any]) -> VideoOptions:
    """Tout vient du navigateur : rien n'est cru sans contrôle."""
    if info["live"]:
        raise VideoError("this trip is still being recorded")
    speed = _choice(body, "speed", SPEEDS)
    quality = _choice(body, "quality", QUALITIES)
    window = _choice(body, "window", WINDOWS)
    offset = body.get("utc_offset_min", 0)
    if isinstance(offset, bool) or not isinstance(offset, int) or abs(offset) > MAX_UTC_OFFSET_MIN:
        raise VideoError("invalid utc_offset_min")
    trip = info["duration_s"]
    start, end = round(_number(body, "start"), 3), round(_number(body, "end"), 3)
    if start < 0 or end > trip + 1 or end <= start:
        raise VideoError("invalid section")
    if (end - start) / speed * QUALITIES[quality][2] / 8 > MAX_VIDEO_BYTES:
        raise VideoError("video too large: raise the speed or shorten the section")
    # Tolérance : la durée connue du navigateur est arrondie, un trajet entier ne doit pas passer pour une portion.
    section = start > SECTION_TOLERANCE_S or end < trip - SECTION_TOLERANCE_S
    return VideoOptions(info["id"], start, end, speed, quality, window, offset, section)


def frame_count(options: VideoOptions) -> int:
    """La dernière image montre la fin exacte : d'où une image de plus que la durée."""
    return max(1, math.ceil((options.end - options.start) / options.speed * FPS)) + 1


def _clock(seconds: float) -> str:
    total = max(0, math.floor(seconds))
    hours, minutes, rest = total // 3600, total % 3600 // 60, total % 60
    return f"{hours}m{minutes:02d}m{rest:02d}" if hours else f"{minutes}m{rest:02d}"


def video_name(options: VideoOptions) -> str:
    section = f"_{_clock(options.start)}-{_clock(options.end)}" if options.section else ""
    return f"dcipher_sandero_{options.session}{section}_x{options.speed}.mp4"


@dataclass
class Job:
    key: str
    options: VideoOptions
    file: str
    state: str = "queued"
    progress: float = 0.0
    error: str | None = None
    cached: bool = False
    process: subprocess.Popen[str] | None = None


class VideoService:
    def __init__(
        self,
        cache: Path,
        sessions: Path,
        defs: Path,
        *,
        device: str = DEFAULT_DEVICE,
        max_gb: float = DEFAULT_CACHE_GB,
        max_days: float = DEFAULT_CACHE_DAYS,
        command: Callable[[Job, Path], list[str]] | None = None,
    ) -> None:
        self.cache = cache
        self.sessions = sessions
        self.defs = defs
        self.device = device
        self.max_bytes = max_gb * 1e9
        self.max_age = max_days * 86400
        self.command = command or self._render_command
        self.jobs: dict[str, Job] = {}
        self.lock = threading.Lock()
        self.pending: queue.Queue[Job | None] = queue.Queue()
        cache.mkdir(parents=True, exist_ok=True)
        for leftover in cache.glob("*.part"):  # rendu interrompu par un redémarrage
            leftover.unlink(missing_ok=True)
        self.prune()
        self.worker = threading.Thread(target=self._work, daemon=True)
        self.worker.start()

    def _render_command(self, job: Job, part: Path) -> list[str]:
        spec = {
            **asdict(job.options),
            "file": job.file,
            "sessions": str(self.sessions),
            "defs": str(self.defs),
            "device": self.device,
            "out": str(part),
        }
        return ["nice", "-n", "10", sys.executable, "-m", "dcipher.server.videorender", json.dumps(spec)]

    def key_of(self, info: dict[str, Any], options: VideoOptions) -> str:
        stat = (self.sessions / info["file"]).stat()
        source = [info["file"], stat.st_size, stat.st_mtime_ns, self.defs.read_bytes().hex(), RENDER_VERSION]
        text = json.dumps([source, asdict(options)], sort_keys=True)
        return hashlib.sha256(text.encode()).hexdigest()[:32]

    def path_of(self, key: str) -> Path:
        return self.cache / f"{key}.mp4"

    def request(self, info: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
        """Une demande venue du navigateur : validée, puis mise en file."""
        return self.submit(info, parse_options(body, info))

    def submit(self, info: dict[str, Any], options: VideoOptions) -> dict[str, Any]:
        key = self.key_of(info, options)
        with self.lock:
            job = self.jobs.get(key)
            if job is not None and job.state in ACTIVE:
                return self._status(job)
            job = Job(key, options, info["file"])
            if self.path_of(key).is_file():
                job.state, job.progress, job.cached = "ready", 1.0, True
            elif sum(j.state in ACTIVE for j in self.jobs.values()) >= MAX_PENDING:
                raise VideoBusy("too many videos in progress")
            else:
                self.pending.put(job)
            self.jobs[key] = job
            return self._status(job)

    def _status(self, job: Job) -> dict[str, Any]:
        ready = job.state == "ready" and self.path_of(job.key).is_file()
        return {
            "key": job.key,
            "state": job.state,
            "progress": job.progress,
            "error": job.error,
            "cached": job.cached,
            "name": video_name(job.options),
            "size": self.path_of(job.key).stat().st_size if ready else None,
        }

    def status(self, key: str) -> dict[str, Any] | None:
        with self.lock:
            job = self.jobs.get(key)
            return self._status(job) if job is not None else None

    def name_of(self, key: str) -> str:
        with self.lock:
            job = self.jobs.get(key)
            return video_name(job.options) if job is not None else f"dcipher_{key}.mp4"

    def cancel(self, key: str) -> bool:
        with self.lock:
            job = self.jobs.get(key)
            if job is None or job.state not in ACTIVE:
                return False
            job.state = "cancelled"
            process = job.process
        if process is not None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGTERM)
        return True

    def close(self) -> None:
        self.pending.put(None)
        self.worker.join(10)

    def _work(self) -> None:
        while True:
            try:
                job = self.pending.get(timeout=PRUNE_EVERY_SECONDS)
            except queue.Empty:  # sans ce réveil, une vidéo expirée resterait tant qu'aucune autre n'est demandée
                self.prune()
                continue
            if job is None:
                return
            if job.state == "queued":
                self._run(job)
                self.prune()

    def _run(self, job: Job) -> None:
        part = self.cache / f"{job.key}.part"
        total = frame_count(job.options)
        with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as errors:
            try:
                process = subprocess.Popen(
                    self.command(job, part),
                    stdout=subprocess.PIPE,
                    stderr=errors,
                    text=True,
                    start_new_session=True,  # l'annulation tue aussi ffmpeg
                )
            except OSError as exc:
                self._finish(job, part, f"could not start the renderer: {exc}")
                return
            with self.lock:
                cancelled = job.state == "cancelled"
                job.process = process
                if not cancelled:
                    job.state = "rendering"
            if cancelled:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGTERM)
            assert process.stdout is not None
            for line in process.stdout:
                with contextlib.suppress(ValueError):
                    job.progress = min(int(line) / total, 1.0)
            code = process.wait()
            errors.seek(0)
            detail = errors.read()[-ERROR_TAIL_CHARS:].strip()
        problem = None if code == 0 and part.is_file() else detail or f"renderer stopped with code {code}"
        self._finish(job, part, problem)

    def _finish(self, job: Job, part: Path, problem: str | None) -> None:
        with self.lock:
            job.process = None
            if job.state == "cancelled":
                problem = "cancelled"
            elif problem is None:
                part.replace(self.path_of(job.key))
                job.state, job.progress = "ready", 1.0
            else:
                job.state, job.error = "failed", problem
        if problem is not None:
            part.unlink(missing_ok=True)

    def prune(self, now: float | None = None) -> None:
        """Retire ce qui dépasse la durée de vie, puis les plus anciennes tant que le cache dépasse sa taille."""
        limit = (time.time() if now is None else now) - self.max_age
        files = []
        for path in self.cache.glob("*.mp4"):
            with contextlib.suppress(FileNotFoundError):
                stat = path.stat()
                if stat.st_mtime < limit:
                    path.unlink(missing_ok=True)
                else:
                    files.append((stat.st_mtime, stat.st_size, path))
        total = sum(size for _, size, _ in files)
        for _, size, path in sorted(files, key=lambda entry: entry[0]):
            if total <= self.max_bytes:
                break
            path.unlink(missing_ok=True)
            total -= size
        with self.lock:
            for key in [k for k, j in self.jobs.items() if j.state == "ready" and not self.path_of(k).is_file()]:
                del self.jobs[key]
