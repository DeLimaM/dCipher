"""The whole-bus archive sent by the board: checked sector by sector, then kept."""

from __future__ import annotations

import json
import os
import struct
import threading
import zlib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import BinaryIO

from ..application.reception import CARD_ID, SECTOR_SIZE, ArchiveFormatError, ArchiveResult, WrittenPiece
from .files import AtomicFile


@dataclass
class ArchiveState:
    """Next sector expected, capture being written, and what was lost on the way."""

    next: int | None = None
    open: str | None = None  # file of the capture being written
    size: int = 0  # bytes of it that are safe
    session: int = 0
    gaps: int = 0
    orphans: int = 0  # sectors left out: the start of their capture is missing

    @classmethod
    def read(cls, path: Path) -> ArchiveState:
        """The state kept in `path`, a new one if the file is missing."""
        return cls(**json.loads(path.read_text(encoding="utf-8"))) if path.exists() else cls()

    def save(self, path: Path) -> None:
        """Keeps the state in `path`."""
        AtomicFile(path).write(json.dumps(asdict(self)).encode())

    def open_capture(self, name: str, session: int) -> None:
        """A new capture starts, in the file `name`."""
        self.open, self.size, self.session = name, 0, session

    def close_capture(self) -> None:
        """The current capture receives nothing more."""
        self.open, self.size, self.session = None, 0, 0


@dataclass(frozen=True)
class Sector:
    """One sector of the board's archive, header checked."""

    seq: int
    session: int
    flags: int
    payload: bytes


SECTOR_HEADER = struct.Struct("<IIIIHBBI")  # signature, card, number, capture, length, flags, 0, CRC
HEADER_SIZE = 32
PAYLOAD_MAX = SECTOR_SIZE - HEADER_SIZE
SECTOR_MAGIC = 0x52414344  # "DCAR"
FLAG_FIRST = 0x01
CRC_COVERED = 20  # header bytes covered by the CRC, before it


class SectorParser:
    """Reads the sectors of one card."""

    def __init__(self, card_id: int) -> None:
        self._card_id = card_id

    @classmethod
    def of_card(cls, card: str) -> SectorParser:
        """The parser of the card named `card` (8 hex digits)."""
        if not CARD_ID.match(card):
            raise ArchiveFormatError("card identifier refused")
        return cls(int(card, 16))

    def parse_chunk(self, first: int, body: bytes) -> list[Sector]:
        """The sectors of `body`, all checked, numbered from `first`."""
        if not body or len(body) % SECTOR_SIZE:
            raise ArchiveFormatError("size is not a whole number of sectors")
        sectors = [self.parse(body[i : i + SECTOR_SIZE]) for i in range(0, len(body), SECTOR_SIZE)]
        for k, sector in enumerate(sectors):
            if sector.seq != first + k:
                raise ArchiveFormatError(f"number {sector.seq} instead of {first + k}")
        return sectors

    def parse(self, raw: bytes) -> Sector:
        """One sector; ArchiveFormatError if its signature, card, length or CRC is wrong."""
        magic, card, seq, session, length, flags, _, crc = SECTOR_HEADER.unpack_from(raw)
        if magic != SECTOR_MAGIC:
            raise ArchiveFormatError("sector signature missing")
        if card != self._card_id:
            raise ArchiveFormatError(f"sector from another archive ({card:08x})")
        if length > PAYLOAD_MAX:
            raise ArchiveFormatError(f"impossible length {length}")
        payload = raw[HEADER_SIZE : HEADER_SIZE + length]
        if zlib.crc32(payload, zlib.crc32(raw[:CRC_COVERED])) != crc:
            raise ArchiveFormatError(f"sector {seq} damaged (CRC)")
        return Sector(seq, session, flags, payload)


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


STATE = "state.json"


class ArchiveStore:
    """Archive sectors received from the board, one folder per card.

    Each capture (first sector flagged) becomes a file in the board's trip format, unfiltered:
    `<number of the first sector>.bin`. A gap in the numbers (sectors overwritten or unreadable on the board) closes
    the current capture: the continuation, without its start, could not be read.

    Sending a chunk already received again changes nothing: the acknowledgement may have been lost. A cut between
    writing the data and writing the state is repaired on the next chunk (file brought back to the size recorded in the
    state).
    """

    def __init__(self, root: Path) -> None:
        self.root = root
        self._lock = threading.Lock()

    def receive(self, card: str, first: int, body: bytes) -> ArchiveResult:
        """Stores the sectors of `body`, numbered from `first`, for card `card`; nothing is written if one is wrong."""
        sectors = SectorParser.of_card(card).parse_chunk(first, body)
        with self._lock:
            folder = self.root / card
            folder.mkdir(parents=True, exist_ok=True)
            state = ArchiveState.read(folder / STATE)
            result = ChunkWriter(folder, state).write(sectors)
            state.save(folder / STATE)
            return result
