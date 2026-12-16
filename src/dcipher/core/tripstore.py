"""The NAS data folder: whole-bus archive, trips cut from it, trip dating.

The archive (`archive/<card>/`) is cut into trips under `bus/<card>/`; trips are published in `sessions/`. Receiving a
chunk (`archive.receive`) and cutting it (`cut`) are separate steps: the reception service acknowledges the board in
between. Used by the NAS reception service. No path to the bus.
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterable
from pathlib import Path

from ..application.ports.archive_result import ArchiveResult
from ..application.ports.written_piece import WrittenPiece
from ..application.reception.cut_archive import CutArchive
from ..application.reception.date_capture import DateCapture
from ..application.reception.name_trip import NameTrip
from ..application.reception.publish_trip import PublishTrip
from ..domain.dating.arrival import Arrival
from ..domain.signals.definitions import Definitions
from ..infrastructure.archive.archive_store import ArchiveStore
from ..infrastructure.board.clock_calibration_file import ClockCalibrationFile
from ..infrastructure.captures.capture_folder import CaptureFolder
from ..infrastructure.captures.capture_store import CaptureStore
from ..infrastructure.captures.trip_assembler import TripAssembler
from ..infrastructure.sessions.session_folder import SessionFolder
from ..infrastructure.sessions.trip_decoder import TripDecoder

SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")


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
        self.clock = ClockCalibrationFile(self.status / "clock.json")
        self._published = SessionFolder(self.sessions, TripDecoder(defs))
        self.cutting = CutArchive(self._open_cutter)
        # A card of the archive without any cut capture yet is resumed too: its cutting may have been waiting.
        parents = [root / "bus", root / "archive"]
        self.cutting.resume({f.name for parent in parents if parent.is_dir() for f in parent.iterdir() if f.is_dir()})

    def _open_cutter(self, card: str) -> CaptureStore:
        folder = CaptureFolder(self.root / "bus" / card, self.root / "archive" / card)
        name = NameTrip(self._published, self.cutting.open_trips)
        publish = PublishTrip(self._published, self.clock)
        trips = TripAssembler(folder, self.sessions, self.defs, name.execute, publish.execute)
        return CaptureStore(folder, trips, DateCapture(self.clock).execute)

    def receive_archive(
        self, card: str, first: int, body: bytes, boot: int = 0, uptime_ms: int = 0, now: float | None = None
    ) -> ArchiveResult:
        """A chunk of the whole-bus archive: kept, then cut into trips."""
        result = self.archive.receive(card, first, body)
        self.cut(card, result.written, boot, uptime_ms, now)
        return result

    def cut(
        self,
        card: str,
        written: Iterable[WrittenPiece],
        boot: int = 0,
        uptime_ms: int = 0,
        now: float | None = None,
    ) -> None:
        """What the archive just wrote (`ArchiveResult.written`) cut into trips."""
        self.cutting.execute(card, written, Arrival(boot, uptime_ms, time.time() if now is None else now))

    def session_ids(self) -> set[str]:
        """The trips being received: they will still change."""
        return self.cutting.open_trips()

    def settle(self, now: float | None = None) -> None:
        """To call regularly: the board may have lost power without saying anything."""
        self.cutting.settle(time.time() if now is None else now)

    def clock_offset(self) -> float:
        """Calibrated offset between the vehicle minute counter and real time (s)."""
        return self.clock.read().offset_s
