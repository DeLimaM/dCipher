"""The file format of a recording: written, and read back in blocks."""

import struct
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from ..domain import recording
from ..domain.recording import RecordingHeader, TripEvent, TripFrame


class TripFormatError(ValueError):
    """The file is not a readable recording."""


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
    11: recording.STOP_START,
    12: recording.SCREEN_LOG,
    13: recording.SCREEN,
}


def parse_header(body: bytes) -> RecordingHeader:
    """What comes before the records."""
    if len(body) < HEADER.size:
        raise TripFormatError("file shorter than its header")
    magic, version, mode, _, boot_id, session, start_uptime_ms, firmware = HEADER.unpack_from(body)
    if magic != MAGIC:
        raise TripFormatError("signature missing")
    if version != VERSION:
        raise TripFormatError(f"version {version} unknown")
    name = firmware.split(b"\0", 1)[0].decode("ascii", "replace")
    return RecordingHeader(MODES.get(mode, "unknown"), boot_id, session, start_uptime_ms, name)


def parse_record(body: bytes, pos: int, ms: int) -> tuple[int, int, TripFrame | TripEvent]:
    """One record from `pos`: (next position, time, content). IndexError if it is incomplete."""
    delay, pos = _read_varint(body, pos)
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


def _read_varint(body: bytes, pos: int) -> tuple[int, int]:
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


READ_BLOCK = 1 << 20  # reading a file in blocks: memory use does not depend on the size of a recording


class TripReader:
    """A recording in a file, read in blocks as often as needed.

    `truncated` is set once a reading ends inside a record: a power cut, or bytes that are not a record.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        with path.open("rb") as file:
            self.header = parse_header(file.read(HEADER.size))
        self.truncated = False

    def __iter__(self) -> Iterator[TripFrame | TripEvent]:
        pending, ms = b"", 0
        with self.path.open("rb") as file:
            file.seek(HEADER.size)
            while block := file.read(READ_BLOCK):
                body, pos = pending + block, 0
                try:
                    while pos < len(body):
                        pos, ms, record = parse_record(body, pos, ms)
                        yield record
                except IndexError:
                    pass  # the rest is in the next block
                except TripFormatError:
                    self.truncated = True
                    return
                pending = body[pos:]
        self.truncated = bool(pending)


class TripWriter:
    """A recording written record by record, in time order: a time going back becomes that of the previous one."""

    def __init__(self, out: BinaryIO, header: RecordingHeader) -> None:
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
        out = bytearray(_varint(ms - self._last))
        self._last = ms
        if isinstance(record, TripFrame):
            out += (len(record.data) << 11 | record.can_id).to_bytes(2, "little") + record.data
        else:
            payload = bytes.fromhex(record.detail)
            out += (EVENT_FLAG | _event_code(record.kind)).to_bytes(2, "little") + bytes([len(payload)]) + payload
        self._out.write(out)


def _varint(value: int) -> bytes:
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
