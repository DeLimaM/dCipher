"""The captures of the archive on disk."""

from __future__ import annotations

import json
from collections.abc import Iterator
from copy import deepcopy
from dataclasses import asdict, dataclass
from pathlib import Path

from ...domain.recording import TripEvent, TripFrame
from ..tripformat import TripStream


@dataclass(frozen=True)
class TripManifest:
    """The session a trip is written in; `done` once it is published."""

    session: str
    done: bool


@dataclass(frozen=True)
class TripState:
    """What is needed to take the trip up again: how it was named and dated, its captures, where the cutting stood."""

    t0: float
    source: str
    approximate: bool
    session: str
    captures: list[str]
    last_engine: float
    last_ts: float


@dataclass(frozen=True)
class CaptureMeta:
    """A capture's board boot, dating and mode, and the trip that was open when it started (`prior`)."""

    boot: int
    start: float
    source: str
    approximate: bool
    mode: str
    firmware: str
    prior: TripState | None = None

    @classmethod
    def of_json(cls, text: str) -> CaptureMeta | None:
        """The metadata kept in `text`, None if it is damaged; unknown keys are ignored."""
        try:
            content = json.loads(text)
            known = {name: content[name] for name in cls.__dataclass_fields__}
            prior = known.pop("prior")
            return cls(**known, prior=TripState(**prior) if prior else None)
        except (ValueError, KeyError, TypeError):
            return None

    def to_json(self) -> str:
        """The form `of_json` reads back."""
        return json.dumps(asdict(self))


@dataclass(frozen=True)
class Capture:
    """A capture of the trip: its file, and the start and time source it was cut with."""

    path: Path
    start: float
    source: str


class CurrentCapture:
    """A capture read as it arrives, its records dated."""

    def __init__(self, name: str, meta: CaptureMeta) -> None:
        self.name = name
        self.meta = meta
        self._stream = TripStream()

    def feed(self, data: bytes) -> Iterator[tuple[float, TripFrame | TripEvent]]:
        """The records completed by `data`, each with its time."""
        for record in self._stream.feed(data):
            yield self.meta.start + record.ms / 1000, record

    def first_frame_in(self, data: bytes) -> float | None:
        """Time of the first frame `data` would complete, None without any; nothing is consumed."""
        records = deepcopy(self._stream).feed(data)
        return next((self.meta.start + r.ms / 1000 for r in records if isinstance(r, TripFrame)), None)


READ_BLOCK = 1 << 20  # reading a file in blocks: memory use does not depend on the size of a capture


class CaptureFolder:
    """The captures written by the archive (`data`), and the cutting state kept next to them (`folder`).

    The state: one description per capture, the name of the last one (`latest`), one manifest per trip (`trips/`).
    """

    def __init__(self, folder: Path, data: Path) -> None:
        self._folder = folder
        self._data = data
        self._trips = folder / "trips"
        self._trips.mkdir(parents=True, exist_ok=True)

    def path(self, capture: str) -> Path:
        """The file of a capture, in the board's format."""
        return self._data / f"{capture}.bin"

    def blocks(self, capture: str) -> Iterator[bytes]:
        """The content of a capture, nothing if its file is missing."""
        try:
            file = self.path(capture).open("rb")
        except FileNotFoundError:
            return
        with file:
            while block := file.read(READ_BLOCK):
                yield block

    def after(self, capture: str) -> list[str]:
        """The captures the archive wrote after this one, in order."""
        return [path.stem for path in sorted(self._data.glob("*.bin")) if path.stem > capture]

    def written_at(self, capture: str) -> float:
        """When the archive last wrote into this capture."""
        return self.path(capture).stat().st_mtime

    def meta(self, capture: str) -> CaptureMeta | None:
        """The description of a capture, None if it is missing or damaged."""
        try:
            return CaptureMeta.of_json((self._folder / f"{capture}.json").read_text(encoding="utf-8"))
        except OSError:
            return None

    def known_meta(self, capture: str) -> CaptureMeta:
        """The description of a capture already cut."""
        meta = self.meta(capture)
        assert meta is not None
        return meta

    def add(self, capture: str, meta: CaptureMeta) -> None:
        """Keeps the description of a new capture, now the last one."""
        (self._folder / f"{capture}.json").write_text(meta.to_json(), encoding="utf-8")
        (self._folder / "latest").write_text(capture, encoding="ascii")

    def latest(self) -> str:
        """The last capture whose cutting started, an empty string before the first one."""
        try:
            return (self._folder / "latest").read_text(encoding="ascii").strip()
        except OSError:
            return ""

    def sources(self, captures: list[str]) -> list[Capture]:
        """These captures, each with the date it was cut with."""
        metas = [(capture, self.known_meta(capture)) for capture in captures]
        return [Capture(self.path(capture), meta.start, meta.source) for capture, meta in metas]

    def has_manifest(self, capture: str, t0: float) -> bool:
        """Whether the trip that starts in this capture, at `t0`, already has its identifier."""
        return self._manifest_path(capture, t0).exists()

    def manifest(self, capture: str, t0: float) -> TripManifest:
        """The identifier of the trip that starts in this capture, at `t0`."""
        content = json.loads(self._manifest_path(capture, t0).read_text(encoding="utf-8"))
        return TripManifest(str(content["session"]), bool(content["done"]))

    def save_manifest(self, capture: str, t0: float, manifest: TripManifest) -> None:
        """Keeps the identifier of a trip, or that it is published."""
        self._manifest_path(capture, t0).write_text(json.dumps(asdict(manifest)), encoding="utf-8")

    def _manifest_path(self, capture: str, t0: float) -> Path:
        """By starting capture and time: the same trip replayed lands on it, two distinct trips never do."""
        return self._trips / f"{capture}-{round(t0 * 1000)}.json"
