"""Binary format of a trip recorded by the standalone board (written by `firmware/components/tripcore`).

40-byte header, then records. A frame: delay in ms since the previous one (varint), 16-bit word `dlc << 11 | id`,
data. Bit 15 of the word set: firmware event, `type = word & 0x7FFF`, then length and content.
"""

from __future__ import annotations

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
SIGNAL_DROPPED, POLL_PAUSED, POLL_RESUMED = "signal_dropped", "poll_paused", "poll_resumed"
POLL_UNSENT, POLL_SENT_AGAIN = "poll_unsent", "poll_sent_again"
EVENT_NAMES = {
    1: "rx_overrun",
    2: "bus_off",
    3: SIGNAL_DROPPED,
    4: "ring_overwrite",
    5: TIME_ANCHOR,
    6: "archive_gap",  # whole-bus archive: records lost before this chunk (core/archive.py)
    7: POLL_PAUSED,  # a polled request that had answered went silent: asked at a long interval until it answers
    8: POLL_RESUMED,
    9: POLL_UNSENT,  # the board's CAN driver refused a request: the engine computer did not receive it
    10: POLL_SENT_AGAIN,
}
MIN_ANCHOR_MS = 1_577_836_800_000  # 2020: below that, the board did not have a valid time yet
ANCHOR_BYTES = 8
READ_BLOCK = 1 << 20  # reading a file in blocks: memory use does not depend on the size of a capture
CLOCK_CAN_ID = 0x350  # bytes 1-3: minutes, the counter runs with the ignition off
CLOCK_MIN_BYTES = 4


# Where the start time of a capture comes from, most reliable first (tripstore.trip_start, CaptureStore).
ANCHOR, SAME_BOOT, CHAINED, VEHICLE_CLOCK, RECEPTION = "anchor", "same_boot", "chained", "vehicle_clock", "reception"


class TripTime(NamedTuple):
    """Start of a trip: time, whether it is approximate, where it comes from."""

    start: float
    approximate: bool
    source: str


class TripFormatError(ValueError):
    """The file is not a readable trip."""


@dataclass(frozen=True)
class TripFrame:
    """One CAN frame of a trip file, `ms` after its start."""

    ms: int
    can_id: int
    data: bytes


@dataclass(frozen=True)
class TripEvent:
    """One event of a trip file, `ms` after its start."""

    ms: int
    kind: str
    detail: str


@dataclass
class Trip:
    """A trip file read whole: header, frames and events."""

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
        """Time between the start and the last frame."""
        return self.frames[-1].ms / 1000 if self.frames else 0.0

    @property
    def clock_reading(self) -> tuple[int, int] | None:
        """First reading of the vehicle minute counter: (ms since the start of the trip, minutes)."""
        for frame in self.frames:
            if frame.can_id == CLOCK_CAN_ID and len(frame.data) >= CLOCK_MIN_BYTES:
                return frame.ms, int.from_bytes(frame.data[1:4], "big")
        return None

    @property
    def anchored_start(self) -> float | None:
        """Real start time (s), from the first valid anchor written by the board."""
        return next((start for event in self.events if (start := anchor_start(event)) is not None), None)


def anchor_start(record: TripFrame | TripEvent) -> float | None:
    """Real start time (s) of the capture, if `record` is a valid time anchor."""
    if not isinstance(record, TripEvent) or record.kind != TIME_ANCHOR:
        return None
    payload = bytes.fromhex(record.detail)
    if len(payload) != ANCHOR_BYTES or (unix_ms := int.from_bytes(payload, "little")) < MIN_ANCHOR_MS:
        return None
    return (unix_ms - record.ms) / 1000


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


def parse_header(body: bytes | bytearray) -> Trip:
    """The header only: a trip without its records."""
    if len(body) < HEADER.size:
        raise TripFormatError("file shorter than its header")
    magic, version, mode, _, boot_id, session, start_uptime_ms, firmware = HEADER.unpack_from(body)
    if magic != MAGIC:
        raise TripFormatError("signature absente")
    if version != VERSION:
        raise TripFormatError(f"version {version} unknown")
    return Trip(
        MODES.get(mode, "unknown"),
        boot_id,
        session,
        start_uptime_ms,
        firmware.split(b"\0", 1)[0].decode("ascii", "replace"),
    )


def _record(body: bytes, pos: int, ms: int) -> tuple[int, int, TripFrame | TripEvent]:
    """One record from `pos`: (next position, time, content). IndexError if it is incomplete."""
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
    """A power cut can truncate the last record: what precedes it is kept."""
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
        out = bytearray(_encode_varint(ms - self._last))
        self._last = ms
        if isinstance(record, TripFrame):
            out += (len(record.data) << 11 | record.can_id).to_bytes(2, "little") + record.data
        else:
            payload = bytes.fromhex(record.detail)
            out += (EVENT_FLAG | _event_code(record.kind)).to_bytes(2, "little") + bytes([len(payload)]) + payload
        self._out.write(out)


class TripStream:
    """The same format received in chunks: a record straddling two chunks waits for the next one."""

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
            self.trip = parse_header(self._pending)
            del self._pending[: HEADER.size]
        body, pos, records = bytes(self._pending), 0, []
        try:
            while pos < len(body):
                pos, self._ms, record = _record(body, pos, self._ms)
                records.append(record)
        except IndexError:
            pass  # the rest arrives with the next chunk
        del self._pending[:pos]
        return records

    @property
    def pending(self) -> int:
        """Bytes of a record started but not complete yet."""
        return len(self._pending)


class TripReader:
    """A file in the board format, read in blocks. `limit`: only its first bytes.

    `truncated` is, once reading is finished, what `parse_trip` would give on the same content.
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
