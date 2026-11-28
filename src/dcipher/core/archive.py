"""Whole-bus archive, sent from the WiCAN's microSD (written by `firmware/components/tripcore/tcarchive.c`).

The board sends its raw sectors, in order: 32-byte header, then the data. Each capture in the archive (first sector
flagged) becomes a file in the trip format (`tripfile.py`), unfiltered: `<number of the first sector>.bin` in the
board's folder. A gap in the numbers (sectors overwritten or unreadable on the board) closes the current capture: the
continuation, without its start, could not be read.

Sending a chunk already received again changes nothing: the acknowledgement may have been lost. A cut between writing
the data and writing the state is repaired on the next chunk (file brought back to the size recorded in the state).
"""

from __future__ import annotations

import json
import os
import re
import struct
import threading
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SECTOR_SIZE = 4096
SECTOR_HEADER = struct.Struct("<IIIIHBBI")  # signature, card, number, capture, length, flags, 0, CRC
HEADER_SIZE = 32
PAYLOAD_MAX = SECTOR_SIZE - HEADER_SIZE
SECTOR_MAGIC = 0x52414344  # "DCAR"
FLAG_FIRST = 0x01
CRC_COVERED = 20  # header bytes covered by the CRC, before it
CARD_ID = re.compile(r"^[0-9a-f]{8}$")
STATE = "state.json"


class ArchiveFormatError(ValueError):
    """The chunk received is not a run of sectors from this card."""


@dataclass(frozen=True)
class Sector:
    """One sector of the board's archive, header checked."""

    seq: int
    session: int
    flags: int
    payload: bytes


Written = tuple[tuple[str, int, bytes], ...]


@dataclass(frozen=True)
class ArchiveResult:
    """Outcome of a chunk received: next expected sector, sectors kept, already there, jumps in the sequence."""

    next_seq: int
    stored: int
    duplicate: int
    gaps: int
    # What was just written, per capture: (file name without `.bin`, offset in the file, bytes).
    written: Written = ()


def parse_sector(raw: bytes, card_id: int) -> Sector:
    """The sector of `raw` from card `card_id`; ArchiveFormatError if its signature, card, length or CRC is wrong."""
    magic, card, seq, session, length, flags, _, crc = SECTOR_HEADER.unpack_from(raw)
    if magic != SECTOR_MAGIC:
        raise ArchiveFormatError("sector signature missing")
    if card != card_id:
        raise ArchiveFormatError(f"sector from another archive ({card:08x})")
    if length > PAYLOAD_MAX:
        raise ArchiveFormatError(f"impossible length {length}")
    payload = raw[HEADER_SIZE : HEADER_SIZE + length]
    if zlib.crc32(payload, zlib.crc32(raw[:CRC_COVERED])) != crc:
        raise ArchiveFormatError(f"sector {seq} damaged (CRC)")
    return Sector(seq, session, flags, payload)


def parse_chunk(card: str, first: int, body: bytes) -> list[Sector]:
    """The whole chunk checked before anything is written."""
    if not CARD_ID.match(card):
        raise ArchiveFormatError("card identifier refused")
    if not body or len(body) % SECTOR_SIZE:
        raise ArchiveFormatError("size is not a whole number of sectors")
    card_id = int(card, 16)
    sectors = [parse_sector(body[i : i + SECTOR_SIZE], card_id) for i in range(0, len(body), SECTOR_SIZE)]
    for k, sector in enumerate(sectors):
        if sector.seq != first + k:
            raise ArchiveFormatError(f"number {sector.seq} instead of {first + k}")
    return sectors


def _atomic_json(path: Path, value: dict[str, Any]) -> None:
    temp = path.with_name(f".{path.name}.tmp")
    with temp.open("w", encoding="utf-8") as fh:
        json.dump(value, fh)
        fh.flush()
        os.fsync(fh.fileno())
    temp.replace(path)


class ArchiveStore:
    """Archive sectors received from the board, one folder per card."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self._lock = threading.Lock()

    def _state(self, folder: Path) -> dict[str, Any]:
        path = folder / STATE
        if not path.exists():
            return {"next": None, "open": None, "size": 0, "session": 0, "gaps": 0, "orphans": 0}
        state: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return state

    def receive(self, card: str, first: int, body: bytes) -> ArchiveResult:
        """Stores the sectors of `body`, numbered from `first`, for card `card`."""
        sectors = parse_chunk(card, first, body)
        with self._lock:
            folder = self.root / card
            folder.mkdir(parents=True, exist_ok=True)
            state = self._state(folder)
            stored = duplicate = gaps = 0
            written: list[tuple[str, int, bytearray]] = []
            out = None
            try:
                if state["open"] is not None and not (folder / state["open"]).exists():
                    self._close(None, state)  # file removed by hand: the continuation no longer attaches to it
                if state["open"] is not None:
                    out = (folder / state["open"]).open("r+b")
                    out.truncate(state["size"])  # what a cut would have added without updating the state
                    out.seek(state["size"])
                for sector in sectors:
                    expected = state["next"]
                    if expected is not None and sector.seq < expected:
                        duplicate += 1
                        continue
                    if expected is not None and sector.seq > expected:
                        gaps += 1
                        state["gaps"] += 1
                        out = self._close(out, state)
                    state["next"] = sector.seq + 1
                    if sector.flags & FLAG_FIRST:
                        out = self._close(out, state)
                        state["open"], state["size"], state["session"] = f"{sector.seq:010d}.bin", 0, sector.session
                        out = (folder / state["open"]).open("wb")
                    elif out is None or sector.session != state["session"]:
                        state["orphans"] += 1  # continuation of a capture whose start is missing
                        out = self._close(out, state)
                        continue
                    out.write(sector.payload)
                    stem = state["open"].removesuffix(".bin")
                    if written and written[-1][0] == stem:
                        written[-1][2].extend(sector.payload)
                    else:
                        written.append((stem, state["size"], bytearray(sector.payload)))
                    state["size"] += len(sector.payload)
                    stored += 1
                if out is not None:
                    out.flush()
                    os.fsync(out.fileno())
            finally:
                if out is not None:
                    out.close()
            _atomic_json(folder / STATE, state)
            pieces = tuple((stem, offset, bytes(data)) for stem, offset, data in written)
            return ArchiveResult(state["next"], stored, duplicate, gaps, pieces)

    @staticmethod
    def _close(out: Any, state: dict[str, Any]) -> None:
        if out is not None:
            out.flush()
            os.fsync(out.fileno())
            out.close()
        state["open"], state["size"], state["session"] = None, 0, 0
