"""Where the cutting of each card stands, on disk."""

import json
from pathlib import Path

from ..application.trips import CutState
from ..domain.cutting import ResumePoint
from ..domain.dating import TripTime
from .files import write_atomically


class CutLedgerFolder:
    """One file per card. Lost, it only costs time: the archive is cut again from its start, under new names."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        folder.mkdir(parents=True, exist_ok=True)

    def read(self, card: str) -> CutState:
        """The state kept, a new one for an unknown card."""
        try:
            stored = json.loads(self._path(card).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return CutState()
        resume = stored["resume"]
        return CutState(ResumePoint(resume["capture"], TripTime(*resume["when"])) if resume else None, stored["names"])

    def save(self, card: str, state: CutState) -> None:
        """Keeps `state` in place of the previous one."""
        resume = None if state.resume is None else state.resume._asdict()
        write_atomically(self._path(card), json.dumps({"resume": resume, "names": state.names}).encode())

    def _path(self, card: str) -> Path:
        return self._folder / f"{card}.json"
