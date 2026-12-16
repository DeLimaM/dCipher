"""Test data shared by the NAS-side tests: board records, whole-bus archive sectors, a running ingest service."""

import contextlib
import http.client
import json
import struct
import threading
import time
import zlib
from pathlib import Path

from dcipher.composition.reception_app import PRINT, ReceptionApp
from dcipher.composition.reception_storage import ReceptionStorage
from dcipher.domain.dating.arrival import Arrival
from dcipher.domain.dating.clock_calibration import ClockCalibration
from dcipher.domain.dating.trip_dater import TripDater
from dcipher.infrastructure.archive.sector_parser import FLAG_FIRST, PAYLOAD_MAX, SECTOR_SIZE
from dcipher.infrastructure.board.board_config_file import BoardConfigFile
from dcipher.infrastructure.captures.capture_store import SETTLE_SECONDS
from dcipher.infrastructure.definitions.definitions_file import DefinitionsFile
from dcipher.infrastructure.tripformat.trip_parser import HEADER, MAGIC

REELLES = Path(__file__).resolve().parents[1] / "definitions.yaml"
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
    return varint(delay) + (0x8000 | kind).to_bytes(2, "little") + bytes([len(payload)]) + payload


def moteur(delai, regime=1600):
    return frame(delai, 0x186, (regime * 8).to_bytes(2, "big") + bytes(6))


def vitesse(delai):
    return frame(delai, 0x354, bytes.fromhex("0FA0"))  # 40.00 km/h


def autre(delai, can_id=0x123):
    """Frame missing from definitions.yaml: a filter would have dropped it."""
    return frame(delai, can_id, bytes(range(8)))


def trip_bytes(records=b"", boot=7, start=1000, mode=1, firmware=b"t1", session=3):
    return HEADER.pack(MAGIC, 1, mode, 0, boot, session, start, firmware) + records


def capture(records, session=1, boot=7, start=1000, mode=0):
    return trip_bytes(records, boot, start, mode, b"auto-20-wican", session)


# A short drive with a read request answered and an event: engine speed, broadcast speed, PID 0D.
TRAJET = b"".join(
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
ROULAGE = b"".join(moteur(50) + autre(25) + autre(25, 0x7FF) for _ in range(600))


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
    """The data folder of the reception, with what the service does in the background done at once."""

    def receive_archive(self, card, first, body, boot=0, uptime_ms=0, now=None):
        """A chunk of the whole-bus archive: kept, then cut into trips."""
        result = self.archive.receive(card, first, body)
        self.cut(card, result.written, boot, uptime_ms, now)
        return result

    def cut(self, card, written, boot=0, uptime_ms=0, now=None):
        self.cutting.execute(card, written, Arrival(boot, uptime_ms, time.time() if now is None else now))

    def session_ids(self):
        """The trips being received: they will still change."""
        return self.cutting.open_trips()

    def settle(self, now=None):
        self.cutting.settle(time.time() if now is None else now)

    def clock_offset(self):
        return self.clock.read().offset_s


def make_ingest_server(store, access, config=None, log=None):
    """The reception service on a free port."""
    server = ReceptionApp(store, config or BoardConfigFile(None), log or PRINT).server(("127.0.0.1", 0), access)
    server.store = store
    return server


def bus_store(tmp_path):
    return TripStore(tmp_path / "data", DefinitionsFile(REELLES).read())


def trip_start(trip, boot_id, uptime_ms, now, clock_offset=None):
    """Time given to a recording that arrives at `now`."""
    calibration = None if clock_offset is None else ClockCalibration(clock_offset)
    return TripDater(calibration).date(trip, Arrival(boot_id, uptime_ms, now))


def bins(store):
    return sorted(store.sessions.glob("*.bin"))


def publish(store, body, first=1, *, session=1, boot=7, uptime_ms=61000, now=NOW):
    """Sends a whole capture through the archive, then lets the trip close: (published ids, next sector)."""
    raw, following = sectors(body, first, session)
    before = {b.stem for b in bins(store)}
    store.receive_archive(CARD, first, raw, boot, uptime_ms, now)
    store.settle(now + SETTLE_SECONDS)
    return sorted({b.stem for b in bins(store)} - before), following


@contextlib.contextmanager
def ingest_server(store, config_path=None, log=None):
    """The reception service on a free port, the board's token set."""
    access = ReceptionApp.access(BOARD_TOKEN)
    server = make_ingest_server(store, access, BoardConfigFile(config_path, BOARD_TOKEN.encode()), log)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


def call(server, method, path, body=b"", *, token=BOARD_TOKEN, headers=None):
    """One request: (status, JSON body or None)."""
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
    conn.request(method, path, body=body, headers={"Authorization": f"Bearer {token}", **(headers or {})})
    response = conn.getresponse()
    raw = response.read()
    conn.close()
    return response.status, json.loads(raw) if raw else None
