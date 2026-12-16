"""A recording written by the NAS."""

from typing import BinaryIO

from ...domain.trip.trip import Trip
from ...domain.trip.trip_event import TripEvent
from ...domain.trip.trip_frame import TripFrame
from .trip_parser import EVENT_FLAG, EVENT_NAMES, HEADER, MAGIC, MODES, VERSION


class TripWriter:
    """The board format written as data comes in, for a trip recomposed by the NAS without keeping it in memory.

    Records arrive in time order; a time going backwards is brought back to the previous one (zero delay).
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
        """Writes one record."""
        ms = max(record.ms, self._last)
        out = bytearray(self._varint(ms - self._last))
        self._last = ms
        if isinstance(record, TripFrame):
            out += (len(record.data) << 11 | record.can_id).to_bytes(2, "little") + record.data
        else:
            payload = bytes.fromhex(record.detail)
            out += (EVENT_FLAG | self._event_code(record.kind)).to_bytes(2, "little") + bytes([len(payload)]) + payload
        self._out.write(out)

    @staticmethod
    def _varint(value: int) -> bytes:
        out = bytearray()
        while True:
            byte = value & 0x7F
            value >>= 7
            out.append(byte | (0x80 if value else 0))
            if not value:
                return bytes(out)

    @staticmethod
    def _event_code(kind: str) -> int:
        for code, name in EVENT_NAMES.items():
            if name == kind:
                return code
        return int(kind.removeprefix("event_"))
