"""Format binaire d'un trajet enregistré par la carte seule (écrit par `firmware/components/tripcore`).

En-tête de 40 octets, puis des enregistrements. Une trame : délai en ms depuis la précédente (varint), mot de 16 bits
`dlc << 11 | id`, données. Bit 15 du mot à 1 : événement du firmware, `type = mot & 0x7FFF`, puis longueur et contenu.
"""

from __future__ import annotations

import io
import struct
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, NamedTuple

MAGIC = b"ETRP"
VERSION = 1
HEADER = struct.Struct("<4sBBHIIQ16s")
MODES = {0: "listen", 1: "poll"}
EVENT_FLAG = 0x8000
TIME_ANCHOR = "time_anchor"
EVENT_NAMES = {
    1: "rx_overrun",
    2: "bus_off",
    3: "signal_dropped",
    4: "ring_overwrite",
    5: TIME_ANCHOR,
    6: "archive_gap",  # archive du bus entier : enregistrements perdus avant ce morceau (core/archive.py)
}
MIN_ANCHOR_MS = 1_577_836_800_000  # 2020 : en dessous, la carte n'avait pas encore d'heure valable
ANCHOR_BYTES = 8
READ_BLOCK = 1 << 20  # lecture d'un fichier par blocs : la mémoire ne dépend pas de la taille d'une capture
CLOCK_CAN_ID = 0x350  # octets 1-3 : minutes, le compteur tourne contact coupé
CLOCK_MIN_BYTES = 4


# D'où vient l'heure de début d'une capture, de la plus sûre à la moins sûre (tripstore.trip_start, CaptureStore).
ANCHOR, SAME_BOOT, CHAINED, VEHICLE_CLOCK, RECEPTION = "anchor", "same_boot", "chained", "vehicle_clock", "reception"


class TripTime(NamedTuple):
    start: float
    approximate: bool
    source: str


class TripFormatError(ValueError):
    """Le fichier n'est pas un trajet lisible."""


@dataclass(frozen=True)
class TripFrame:
    ms: int
    can_id: int
    data: bytes


@dataclass(frozen=True)
class TripEvent:
    ms: int
    kind: str
    detail: str


@dataclass
class Trip:
    mode: str
    boot_id: int
    session: int
    start_uptime_ms: int
    firmware: str
    frames: list[TripFrame] = field(default_factory=list)
    events: list[TripEvent] = field(default_factory=list)
    truncated: bool = False

    @property
    def duration_s(self) -> float:
        return self.frames[-1].ms / 1000 if self.frames else 0.0

    @property
    def clock_reading(self) -> tuple[int, int] | None:
        """Premier relevé du compteur de minutes du véhicule : (ms depuis le début du trajet, minutes)."""
        for frame in self.frames:
            if frame.can_id == CLOCK_CAN_ID and len(frame.data) >= CLOCK_MIN_BYTES:
                return frame.ms, int.from_bytes(frame.data[1:4], "big")
        return None

    @property
    def anchored_start(self) -> float | None:
        """Heure réelle du début (s), d'après le premier repère valable écrit par la carte."""
        return next((start for event in self.events if (start := anchor_start(event)) is not None), None)


def anchor_start(record: TripFrame | TripEvent) -> float | None:
    """Heure réelle (s) du début de la capture, si `record` est un repère d'heure valable."""
    if not isinstance(record, TripEvent) or record.kind != TIME_ANCHOR:
        return None
    payload = bytes.fromhex(record.detail)
    if len(payload) != ANCHOR_BYTES or (unix_ms := int.from_bytes(payload, "little")) < MIN_ANCHOR_MS:
        return None
    return (unix_ms - record.ms) / 1000


def _varint(body: bytes, pos: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = body[pos]  # IndexError : fin de fichier au milieu d'un enregistrement
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
        if shift > 35:
            raise TripFormatError("délai illisible")


def parse_header(body: bytes | bytearray) -> Trip:
    """L'en-tête seul : un trajet sans ses enregistrements."""
    if len(body) < HEADER.size:
        raise TripFormatError("fichier plus court que l'en-tête")
    magic, version, mode, _, boot_id, session, start_uptime_ms, firmware = HEADER.unpack_from(body)
    if magic != MAGIC:
        raise TripFormatError("signature absente")
    if version != VERSION:
        raise TripFormatError(f"version {version} inconnue")
    return Trip(
        MODES.get(mode, "unknown"),
        boot_id,
        session,
        start_uptime_ms,
        firmware.split(b"\0", 1)[0].decode("ascii", "replace"),
    )


def _record(body: bytes, pos: int, ms: int) -> tuple[int, int, TripFrame | TripEvent]:
    """Un enregistrement à partir de `pos` : (position suivante, temps, contenu). IndexError s'il est incomplet."""
    delay, pos = _varint(body, pos)
    if pos + 2 > len(body):
        raise IndexError
    word = int.from_bytes(body[pos : pos + 2], "little")
    pos += 2
    ms += delay
    if word & EVENT_FLAG:
        size = body[pos]
        pos += 1
        if pos + size > len(body):
            raise IndexError
        kind = word & ~EVENT_FLAG
        return pos + size, ms, TripEvent(ms, EVENT_NAMES.get(kind, f"event_{kind}"), body[pos : pos + size].hex())
    dlc = word >> 11
    if dlc > 8:
        raise TripFormatError(f"dlc {dlc} impossible")
    if pos + dlc > len(body):
        raise IndexError
    return pos + dlc, ms, TripFrame(ms, word & 0x7FF, body[pos : pos + dlc])


def parse_trip(body: bytes) -> Trip:
    """Une coupure d'alimentation peut couper le dernier enregistrement : on garde ce qui précède."""
    trip = parse_header(body)
    pos, ms = HEADER.size, 0
    try:
        while pos < len(body):
            pos, ms, record = _record(body, pos, ms)
            (trip.frames if isinstance(record, TripFrame) else trip.events).append(record)  # type: ignore[arg-type]
    except IndexError:
        trip.truncated = True
    return trip


def _encode_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _event_code(kind: str) -> int:
    for code, name in EVENT_NAMES.items():
        if name == kind:
            return code
    return int(kind.removeprefix("event_"))


class TripWriter:
    """Le format de la carte écrit au fil de l'eau, pour un trajet recomposé par le NAS sans le garder en mémoire.

    Les enregistrements arrivent dans l'ordre du temps ; un temps qui recule est ramené au précédent (délai nul).
    """

    def __init__(self, out: BinaryIO, header: Trip) -> None:
        mode = next((code for code, name in MODES.items() if name == header.mode), 0)
        firmware = header.firmware.encode("ascii", "replace")
        self._out = out
        self._last = 0
        out.write(
            HEADER.pack(MAGIC, VERSION, mode, 0, header.boot_id, header.session, header.start_uptime_ms, firmware)
        )

    def add(self, record: TripFrame | TripEvent) -> None:
        ms = max(record.ms, self._last)
        out = bytearray(_encode_varint(ms - self._last))
        self._last = ms
        if isinstance(record, TripFrame):
            out += (len(record.data) << 11 | record.can_id).to_bytes(2, "little") + record.data
        else:
            payload = bytes.fromhex(record.detail)
            out += (EVENT_FLAG | _event_code(record.kind)).to_bytes(2, "little") + bytes([len(payload)]) + payload
        self._out.write(out)


def encode_trip(trip: Trip) -> bytes:
    """Le format de la carte, pour un trajet tenu en mémoire."""
    out = io.BytesIO()
    writer = TripWriter(out, trip)
    for record in sorted([*trip.frames, *trip.events], key=lambda r: r.ms):
        writer.add(record)
    return out.getvalue()


class TripStream:
    """Le même format reçu par morceaux : un enregistrement à cheval sur deux morceaux attend le suivant."""

    def __init__(self) -> None:
        self.trip: Trip | None = None
        self._pending = bytearray()
        self._ms = 0

    def feed(self, chunk: bytes) -> list[TripFrame | TripEvent]:
        self._pending += chunk
        if self.trip is None:
            if len(self._pending) < HEADER.size:
                return []
            self.trip = parse_header(self._pending)
            del self._pending[: HEADER.size]
        body, pos, records = bytes(self._pending), 0, []
        try:
            while pos < len(body):
                pos, self._ms, record = _record(body, pos, self._ms)
                records.append(record)
        except IndexError:
            pass  # la suite arrive avec le morceau suivant
        del self._pending[:pos]
        return records

    @property
    def pending(self) -> int:
        """Octets d'un enregistrement commencé mais pas encore entier."""
        return len(self._pending)


class TripReader:
    """Un fichier au format de la carte, lu par blocs. `limit` : seulement ses premiers octets.

    `truncated` vaut, une fois la lecture finie, ce que donnerait `parse_trip` sur le même contenu.
    """

    def __init__(self, path: Path, limit: int | None = None) -> None:
        self.path = path
        self.limit = limit
        with path.open("rb") as fh:
            self.header = parse_header(fh.read(HEADER.size))
        self.truncated = False

    def __iter__(self) -> Iterator[TripFrame | TripEvent]:
        stream = TripStream()
        left = self.limit
        with self.path.open("rb") as fh:
            while left is None or left > 0:
                block = fh.read(READ_BLOCK if left is None else min(READ_BLOCK, left))
                if not block:
                    break
                if left is not None:
                    left -= len(block)
                yield from stream.feed(block)
        self.truncated = stream.pending > 0
