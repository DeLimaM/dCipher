"""Test data shared by the NAS-side tests: board records, whole-bus archive sectors, a running ingest service."""

import contextlib
import http.client
import json
import struct
import threading
import zlib
from pathlib import Path

from dcipher.composition.reception_app import ReceptionStorage, board_access, reception_server
from dcipher.domain.dating import Arrival
from dcipher.infrastructure.archive import FLAG_FIRST, PAYLOAD_MAX, SECTOR_SIZE
from dcipher.infrastructure.board.settings import BoardConfigFile
from dcipher.infrastructure.definitions import read_definitions
from dcipher.infrastructure.tripformat import EVENT_FLAG, HEADER, MAGIC, TripReader

DEFINITIONS = Path(__file__).resolve().parents[1] / "definitions.yaml"
BOARD_TOKEN = "b" * 40
OTHER_TOKEN = "l" * 40  # well formed, but not the board's
CARD = "0a0b0c0d"
CARD_ID = 0x0A0B0C0D
NOW = 1_800_000_000.0


def varint(value):
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def frame(delay, can_id, data):
    return varint(delay) + (len(data) << 11 | can_id).to_bytes(2, "little") + data


def event(delay, kind, payload=b"\x01"):
    return varint(delay) + (EVENT_FLAG | kind).to_bytes(2, "little") + bytes([len(payload)]) + payload


def anchor(delay, unix_s):
    """The time the board received from the NAS, as it writes it in a capture."""
    return event(delay, 5, round(unix_s * 1000).to_bytes(8, "little"))


def engine(delay, rpm=1600):
    return frame(delay, 0x186, (rpm * 8).to_bytes(2, "big") + bytes(6))


def other(delay, can_id=0x123):
    """Frame missing from definitions.yaml: a filter would have dropped it."""
    return frame(delay, can_id, bytes(range(8)))


def clock(delay, minutes):
    """The vehicle's minute counter."""
    return frame(delay, 0x350, b"\x00" + minutes.to_bytes(3, "big") + bytes(4))


def recording(records=b"", boot=7, start=1000, mode=1, firmware=b"t1", session=3):
    return HEADER.pack(MAGIC, 1, mode, 0, boot, session, start, firmware) + records


def capture(records, session=1, boot=7, start=1000, mode=0):
    return recording(records, boot, start, mode, b"auto-20-wican", session)


# A short drive with a read request answered and an event: engine speed, broadcast speed, PID 0D.
SHORT_DRIVE = b"".join(
    [
        frame(0, 0x186, bytes.fromhex("3200400000000000")),  # 1600 rpm: the trip starts here
        frame(0, 0x354, bytes.fromhex("0FA0")),  # 40.00 km/h
        frame(100, 0x186, bytes.fromhex("3200400000000000")),
        frame(100, 0x7E8, bytes.fromhex("03410D2A55555555")),  # PID 0D: 42 km/h
        event(50, 1, b"\x02\x00\x00\x00"),
        frame(50, 0x5DE, bytes.fromhex("0000000000000002")),
    ]
)


# One minute of whole bus: engine speed every 100 ms, other frames in between.
ONE_MINUTE = b"".join(engine(50) + other(25) + other(25, 0x7FF) for _ in range(600))


def sector(seq, payload, session=1, flags=0, card=CARD_ID):
    head = struct.pack("<IIIIHBB", 0x52414344, card, seq, session, len(payload), flags, 0)
    raw = head + struct.pack("<I", zlib.crc32(payload, zlib.crc32(head))) + b"\xff" * 8 + payload
    return raw + bytes(SECTOR_SIZE - len(raw))


def sectors(body, first, session=1, card=CARD_ID):
    """A capture split into sectors, the first one flagged: (sectors, number of the next one)."""
    parts = [body[i : i + PAYLOAD_MAX] for i in range(0, len(body), PAYLOAD_MAX)]
    raw = b"".join(sector(first + k, p, session, FLAG_FIRST if k == 0 else 0, card) for k, p in enumerate(parts))
    return raw, first + len(parts)


class TripStore(ReceptionStorage):
    """The data folder of the reception; the tests do themselves what the service does on its thread."""

    def receive(self, first, raw, *, boot=0, uptime_ms=0, now=NOW, card=CARD):
        """A chunk of the whole-bus archive arrives."""
        result = self.archive.receive(card, first, raw, Arrival(boot, uptime_ms, now))
        self.trips.expect(card)
        return result

    def make_trips(self):
        """The upload is over: everything there is to make is made."""
        self.trips.upload_over()
        while self.trips.work():
            pass

    def recordings(self):
        """The recordings of the trips, oldest first."""
        return sorted(self.sessions.glob("*.bin"))

    def frame_times(self):
        """For each trip, the time of its frames in milliseconds."""
        return [[record.ms for record in frames_of(path)] for path in self.recordings()]


def frames_of(path):
    """The frames of a recording, its events left out."""
    return [record for record in TripReader(path) if hasattr(record, "can_id")]


def trip_store(tmp_path):
    return TripStore(tmp_path / "data", read_definitions(DEFINITIONS))


def make_trip(store, body, first=1, *, session=1, boot=7, uptime_ms=61000, now=NOW):
    """Sends a whole capture through the archive and makes its trips: (identifiers of the new ones, next sector)."""
    raw, following = sectors(body, first, session)
    before = {path.stem for path in store.recordings()}
    store.receive(first, raw, boot=boot, uptime_ms=uptime_ms, now=now)
    store.make_trips()
    return sorted({path.stem for path in store.recordings()} - before), following


def make_ingest_server(store, access, config=None):
    """The reception service on a free port."""
    server = reception_server(("127.0.0.1", 0), access, store, config or BoardConfigFile(None))
    server.store = store
    return server


@contextlib.contextmanager
def serving(server):
    """The server answers until the end of the block."""
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


@contextlib.contextmanager
def ingest_server(store, config_path=None):
    """The reception service on a free port, the board's token set."""
    access = board_access(BOARD_TOKEN)
    with serving(make_ingest_server(store, access, BoardConfigFile(config_path, BOARD_TOKEN.encode()))) as server:
        yield server


def call(server, method, path, body=b"", *, token=BOARD_TOKEN, headers=None):
    """One request: (status, JSON body or None)."""
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
    conn.request(method, path, body=body, headers={"Authorization": f"Bearer {token}", **(headers or {})})
    response = conn.getresponse()
    raw = response.read()
    conn.close()
    return response.status, json.loads(raw) if raw else None
