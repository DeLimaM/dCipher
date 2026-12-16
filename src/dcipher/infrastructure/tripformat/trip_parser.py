"""Binary format of a trip recorded by the standalone board (written by `firmware/components/tripcore`).

40-byte header, then records. A frame: delay in ms since the previous one (varint), 16-bit word `dlc << 11 | id`,
data. Bit 15 of the word set: firmware event, `type = word & 0x7FFF`, then length and content.
"""

import struct

from ...domain.trip import trip_event
from ...domain.trip.trip import Trip
from ...domain.trip.trip_event import TripEvent
from ...domain.trip.trip_frame import TripFrame
from .trip_format_error import TripFormatError

MAGIC = b"ETRP"
VERSION = 1
HEADER = struct.Struct("<4sBBHIIQ16s")
MODES = {0: "listen", 1: "poll"}
EVENT_FLAG = 0x8000
EVENT_NAMES = {
    1: trip_event.RX_OVERRUN,
    2: trip_event.BUS_OFF,
    3: trip_event.SIGNAL_DROPPED,
    4: trip_event.RING_OVERWRITE,
    5: trip_event.TIME_ANCHOR,
    6: trip_event.ARCHIVE_GAP,
    7: trip_event.POLL_PAUSED,
    8: trip_event.POLL_RESUMED,
    9: trip_event.POLL_UNSENT,
    10: trip_event.POLL_SENT_AGAIN,
}


class TripParser:
    """Reads a recording from its bytes."""

    @classmethod
    def parse(cls, body: bytes) -> Trip:
        """The whole recording. A power cut can truncate the last record: what precedes it is kept."""
        trip = cls.header(body)
        pos, ms = HEADER.size, 0
        try:
            while pos < len(body):
                pos, ms, record = cls.record(body, pos, ms)
                (trip.frames if isinstance(record, TripFrame) else trip.events).append(record)  # type: ignore[arg-type]
        except IndexError:
            trip.truncated = True
        return trip

    @staticmethod
    def header(body: bytes | bytearray) -> Trip:
        """The header only: a trip without its records."""
        if len(body) < HEADER.size:
            raise TripFormatError("file shorter than its header")
        magic, version, mode, _, boot_id, session, start_uptime_ms, firmware = HEADER.unpack_from(body)
        if magic != MAGIC:
            raise TripFormatError("signature absente")
        if version != VERSION:
            raise TripFormatError(f"version {version} unknown")
        name = firmware.split(b"\0", 1)[0].decode("ascii", "replace")
        return Trip(MODES.get(mode, "unknown"), boot_id, session, start_uptime_ms, name)

    @classmethod
    def record(cls, body: bytes, pos: int, ms: int) -> tuple[int, int, TripFrame | TripEvent]:
        """One record from `pos`: (next position, time, content). IndexError if it is incomplete."""
        delay, pos = cls._varint(body, pos)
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

    @staticmethod
    def _varint(body: bytes, pos: int) -> tuple[int, int]:
        value = shift = 0
        while True:
            byte = body[pos]  # IndexError: end of file in the middle of a record
            pos += 1
            value |= (byte & 0x7F) << shift
            if not byte & 0x80:
                return value, pos
            shift += 7
            if shift > 35:
                raise TripFormatError("unreadable delay")
