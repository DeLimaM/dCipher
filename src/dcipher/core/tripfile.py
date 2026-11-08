"""Format binaire d'un trajet enregistré par la carte seule (écrit par `firmware/components/tripcore`).

En-tête de 40 octets, puis des enregistrements. Une trame : délai en ms depuis la précédente (varint), mot de 16 bits
`dlc << 11 | id`, données. Bit 15 du mot à 1 : événement du firmware, `type = mot & 0x7FFF`, puis longueur et contenu.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

MAGIC = b"ETRP"
VERSION = 1
HEADER = struct.Struct("<4sBBHIIQ16s")
MODES = {0: "listen", 1: "poll"}
EVENT_FLAG = 0x8000
TIME_ANCHOR = "time_anchor"
EVENT_NAMES = {1: "rx_overrun", 2: "bus_off", 3: "signal_dropped", 4: "ring_overwrite", 5: TIME_ANCHOR}
MIN_ANCHOR_MS = 1_577_836_800_000  # 2020 : en dessous, la carte n'avait pas encore d'heure valable
ANCHOR_BYTES = 8
CLOCK_CAN_ID = 0x350  # octets 1-3 : minutes, le compteur tourne contact coupé (trames.md)
CLOCK_MIN_BYTES = 4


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
        for event in self.events:
            payload = bytes.fromhex(event.detail) if event.kind == TIME_ANCHOR else b""
            if len(payload) == ANCHOR_BYTES and (unix_ms := int.from_bytes(payload, "little")) >= MIN_ANCHOR_MS:
                return (unix_ms - event.ms) / 1000
        return None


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


def parse_trip(body: bytes) -> Trip:
    """Une coupure d'alimentation peut couper le dernier enregistrement : on garde ce qui précède."""
    if len(body) < HEADER.size:
        raise TripFormatError("fichier plus court que l'en-tête")
    magic, version, mode, _, boot_id, session, start_uptime_ms, firmware = HEADER.unpack_from(body)
    if magic != MAGIC:
        raise TripFormatError("signature absente")
    if version != VERSION:
        raise TripFormatError(f"version {version} inconnue")
    trip = Trip(
        MODES.get(mode, "unknown"),
        boot_id,
        session,
        start_uptime_ms,
        firmware.split(b"\0", 1)[0].decode("ascii", "replace"),
    )
    pos, ms = HEADER.size, 0
    try:
        while pos < len(body):
            delay, pos = _varint(body, pos)
            word = int.from_bytes(body[pos : pos + 2], "little")
            if pos + 2 > len(body):
                raise IndexError
            pos += 2
            ms += delay
            if word & EVENT_FLAG:
                size = body[pos]
                pos += 1
                if pos + size > len(body):
                    raise IndexError
                kind = word & ~EVENT_FLAG
                trip.events.append(TripEvent(ms, EVENT_NAMES.get(kind, f"event_{kind}"), body[pos : pos + size].hex()))
                pos += size
                continue
            dlc = word >> 11
            if dlc > 8:
                raise TripFormatError(f"dlc {dlc} impossible")
            if pos + dlc > len(body):
                raise IndexError
            trip.frames.append(TripFrame(ms, word & 0x7FF, body[pos : pos + dlc]))
            pos += dlc
    except IndexError:
        trip.truncated = True
    return trip
