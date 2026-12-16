"""Writing a chunk of the archive."""

import os
from pathlib import Path
from typing import BinaryIO

from ...application.ports.archive_result import ArchiveResult
from ...application.ports.written_piece import WrittenPiece
from .archive_state import ArchiveState
from .sector import Sector
from .sector_parser import FLAG_FIRST


class ChunkWriter:
    """Adds the sectors of one chunk to the captures of a card's folder."""

    def __init__(self, folder: Path, state: ArchiveState) -> None:
        self._folder = folder
        self._state = state
        self._out: BinaryIO | None = None
        self._stored = self._duplicate = self._gaps = 0
        self._written: list[tuple[str, int, bytearray]] = []

    def write(self, sectors: list[Sector]) -> ArchiveResult:
        """Writes `sectors` to the disk and brings the state up to date."""
        try:
            self._continue_capture()
            for sector in sectors:
                self._add(sector)
            if self._out is not None:
                self._sync(self._out)
        finally:
            if self._out is not None:
                self._out.close()
        pieces = tuple(WrittenPiece(stem, offset, bytes(data)) for stem, offset, data in self._written)
        assert self._state.next is not None  # a chunk holds at least one sector
        return ArchiveResult(self._state.next, self._stored, self._duplicate, self._gaps, pieces)

    def _continue_capture(self) -> None:
        """Opens the capture left open by the previous chunk, at the size the state knows."""
        if self._state.open is None:
            return
        path = self._folder / self._state.open
        if not path.exists():  # file removed by hand: the continuation no longer attaches to it
            self._state.close_capture()
            return
        self._out = path.open("r+b")
        self._out.truncate(self._state.size)  # what a cut would have added without updating the state
        self._out.seek(self._state.size)

    def _add(self, sector: Sector) -> None:
        state = self._state
        if state.next is not None and sector.seq < state.next:
            self._duplicate += 1
            return
        if state.next is not None and sector.seq > state.next:
            self._gaps += 1
            state.gaps += 1
            self._close_capture()
        state.next = sector.seq + 1
        if sector.flags & FLAG_FIRST:
            self._close_capture()
            name = f"{sector.seq:010d}.bin"
            state.open_capture(name, sector.session)
            self._out = (self._folder / name).open("wb")
        elif self._out is None or sector.session != state.session:
            state.orphans += 1  # continuation of a capture whose start is missing
            self._close_capture()
            return
        self._append(sector.payload)

    def _append(self, payload: bytes) -> None:
        assert self._out is not None and self._state.open is not None
        self._out.write(payload)
        stem = self._state.open.removesuffix(".bin")
        if self._written and self._written[-1][0] == stem:
            self._written[-1][2].extend(payload)
        else:
            self._written.append((stem, self._state.size, bytearray(payload)))
        self._state.size += len(payload)
        self._stored += 1

    def _close_capture(self) -> None:
        if self._out is not None:
            self._sync(self._out)
            self._out.close()
            self._out = None
        self._state.close_capture()

    @staticmethod
    def _sync(out: BinaryIO) -> None:
        out.flush()
        os.fsync(out.fileno())
