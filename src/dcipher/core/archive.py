"""Archive du bus entier, envoyée par la microSD du WiCAN (écrite par `firmware/components/tripcore/tcarchive.c`).

La carte envoie ses secteurs bruts, dans l'ordre : en-tête de 32 octets, puis les données. Chaque capture de
l'archive (premier secteur marqué) devient un fichier au format des trajets (`tripfile.py`), sans filtre :
`<numéro du premier secteur>.bin` dans le dossier de la carte. Un trou dans les numéros (secteurs écrasés ou illisibles
sur la carte) ferme la capture en cours : la suite, sans son début, ne se lirait pas.

Renvoyer un morceau déjà reçu ne change rien : l'accusé a pu se perdre. Une coupure entre l'écriture des données et
celle de l'état est réparée au morceau suivant (fichier ramené à la taille notée dans l'état).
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
SECTOR_HEADER = struct.Struct("<IIIIHBBI")  # signature, carte, numéro, capture, longueur, drapeaux, 0, CRC
HEADER_SIZE = 32
PAYLOAD_MAX = SECTOR_SIZE - HEADER_SIZE
SECTOR_MAGIC = 0x52414344  # « DCAR »
FLAG_FIRST = 0x01
CRC_COVERED = 20  # octets d'en-tête sous le CRC, avant lui
CARD_ID = re.compile(r"^[0-9a-f]{8}$")
STATE = "state.json"


class ArchiveFormatError(ValueError):
    """Le morceau reçu n'est pas une suite de secteurs de cette carte."""


@dataclass(frozen=True)
class Sector:
    seq: int
    session: int
    flags: int
    payload: bytes


@dataclass(frozen=True)
class ArchiveResult:
    next_seq: int
    stored: int
    duplicate: int
    gaps: int
    # Ce qui vient d'être écrit, par capture : (nom du fichier sans `.bin`, offset dans le fichier, octets).
    written: tuple[tuple[str, int, bytes], ...] = ()


def parse_sector(raw: bytes, card_id: int) -> Sector:
    magic, card, seq, session, length, flags, _, crc = SECTOR_HEADER.unpack_from(raw)
    if magic != SECTOR_MAGIC:
        raise ArchiveFormatError("signature de secteur absente")
    if card != card_id:
        raise ArchiveFormatError(f"secteur d'une autre archive ({card:08x})")
    if length > PAYLOAD_MAX:
        raise ArchiveFormatError(f"longueur {length} impossible")
    payload = raw[HEADER_SIZE : HEADER_SIZE + length]
    if zlib.crc32(payload, zlib.crc32(raw[:CRC_COVERED])) != crc:
        raise ArchiveFormatError(f"secteur {seq} abîmé (CRC)")
    return Sector(seq, session, flags, payload)


def parse_chunk(card: str, first: int, body: bytes) -> list[Sector]:
    """Tout le morceau contrôlé avant d'en écrire quoi que ce soit."""
    if not CARD_ID.match(card):
        raise ArchiveFormatError("identifiant de carte refusé")
    if not body or len(body) % SECTOR_SIZE:
        raise ArchiveFormatError("taille qui n'est pas un nombre entier de secteurs")
    card_id = int(card, 16)
    sectors = [parse_sector(body[i : i + SECTOR_SIZE], card_id) for i in range(0, len(body), SECTOR_SIZE)]
    for k, sector in enumerate(sectors):
        if sector.seq != first + k:
            raise ArchiveFormatError(f"numéro {sector.seq} au lieu de {first + k}")
    return sectors


def _atomic_json(path: Path, value: dict[str, Any]) -> None:
    temp = path.with_name(f".{path.name}.tmp")
    with temp.open("w", encoding="utf-8") as fh:
        json.dump(value, fh)
        fh.flush()
        os.fsync(fh.fileno())
    temp.replace(path)


class ArchiveStore:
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
                    self._close(None, state)  # fichier retiré à la main : la suite ne s'y rattache plus
                if state["open"] is not None:
                    out = (folder / state["open"]).open("r+b")
                    out.truncate(state["size"])  # ce qu'une coupure aurait ajouté sans mettre l'état à jour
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
                        state["orphans"] += 1  # suite d'une capture dont le début manque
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
