"""Raw sectors of the board's microSD (written by `firmware/components/tripcore/tcarchive.c`)."""

from __future__ import annotations

import struct
import zlib

from ...application.ports.archive_format_error import ArchiveFormatError
from ...application.ports.archive_repository import CARD_ID, SECTOR_SIZE
from .sector import Sector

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
