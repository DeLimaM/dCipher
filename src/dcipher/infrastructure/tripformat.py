"""The file format of a recording: written, read back, parsed."""

import struct
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from ..domain import recording
from ..domain.recording import Trip, TripEvent, TripFrame


class TripFormatError(ValueError):
    """The file is not a readable trip."""


MAGIC = b"ETRP"
VERSION = 1
HEADER = struct.Struct("<4sBBHIIQ16s")
MODES = {0: "listen", 1: "poll"}
EVENT_FLAG = 0x8000
EVENT_NAMES = {
    1: recording.RX_OVERRUN,
    2: recording.BUS_OFF,
    3: recording.SIGNAL_DROPPED,
    4: recording.RING_OVERWRITE,
    5: recording.TIME_ANCHOR,
    6: recording.ARCHIVE_GAP,
    7: recording.POLL_PAUSED,
    8: recording.POLL_RESUMED,
    9: recording.POLL_UNSENT,
    10: recording.POLL_SENT_AGAIN,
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


class TripStream:
    """The board's format received in chunks: a record straddling two chunks waits for the next one."""

    def __init__(self) -> None:
        self.trip: Trip | None = None
        self._pending = bytearray()
        self._ms = 0

    def feed(self, chunk: bytes) -> list[TripFrame | TripEvent]:
        """Records completed by `chunk`."""
        self._pending += chunk
        if self.trip is None:
            if len(self._pending) < HEADER.size:
                return []
            self.trip = TripParser.header(self._pending)
            del self._pending[: HEADER.size]
        body, pos, records = bytes(self._pending), 0, []
        try:
            while pos < len(body):
                pos, self._ms, record = TripParser.record(body, pos, self._ms)
                records.append(record)
        except IndexError:
            pass  # the rest arrives with the next chunk
        del self._pending[:pos]
        return records

    @property
    def pending(self) -> int:
        """Bytes of a record started but not complete yet."""
        return len(self._pending)


READ_BLOCK = 1 << 20  # reading a file in blocks: memory use does not depend on the size of a capture


class TripReader:
    """A file in the board format, read in blocks. `limit`: only its first bytes.

    `truncated` is, once reading is finished, what `TripParser.parse` would give on the same content.
    """

    def __init__(self, path: Path, limit: int | None = None) -> None:
        self.path = path
        self.limit = limit
        with path.open("rb") as fh:
            self.header = TripParser.header(fh.read(HEADER.size))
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
