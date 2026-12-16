"""The files behind the cutting of one card."""

import json
from collections.abc import Iterator
from dataclasses import asdict
from pathlib import Path

from .capture import Capture
from .capture_meta import CaptureMeta
from .trip_manifest import TripManifest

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
