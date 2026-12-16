"""The NAS as it is used: the board's client on the reception service, a browser on the dashboard, same folder.

Each scenario is something that happened on the car or the NAS, or is likely to. Both services run over HTTP, as their
containers do; what the board sends comes from `tripdata`, or from real trips for `test_reference_trips.py`.
"""

import contextlib
import errno
import gzip
import hashlib
import http.client
import json
import threading
import time

import pytest
from tripdata import (
    BOARD_TOKEN,
    CARD_ID,
    REELLES,
    SECTOR_SIZE,
    autre,
    capture,
    event,
    frame,
    ingest_server,
    moteur,
    sectors,
)

from dcipher.application.reception.cut_archive import RETRY_SECONDS
from dcipher.cli import main
from dcipher.core.tripstore import TripStore
from dcipher.infrastructure.captures.capture_store import SETTLE_SECONDS
from dcipher.infrastructure.captures.live_session import LiveSession
from dcipher.infrastructure.captures.trip_rebuilder import TripRebuilder
from dcipher.infrastructure.definitions.definitions_file import DefinitionsFile
from dcipher.infrastructure.files.atomic_file import AtomicFile
from dcipher.infrastructure.tripformat.trip_parser import TripParser
from dcipher.viewer.sessions import SessionStore
from dcipher.viewer.webserver import make_server

BATCH = 64  # sectors the board sends at a time
NOW = float(int(time.time()) - 86400)  # yesterday: a time ahead of the NAS is refused


def anchor(unix_s):
    """The time the board received from the NAS, as it writes it in the archive."""
    return event(0, 5, int(unix_s * 1000).to_bytes(8, "little"))


def drive(minutes=2, anchored_at=None):
    """Around 1600 rpm and 40 km/h, both moving every second; with the time known 10 s after the start, if given."""
    seconds = [
        b"".join(
            moteur(100, 1600 + s % 7) + frame(0, 0x354, (4000 + s % 5).to_bytes(2, "big")) + autre(0) for _ in range(10)
        )
        for s in range(60 * minutes)
    ]
    if anchored_at is not None:
        seconds.insert(10, anchor(anchored_at + 10))
    return b"".join(seconds)


class Nas:
    """The two services over one data folder, restartable."""

    def __init__(self, root):
        self.root = root
        self.sessions = root / "sessions"
        self.defs = DefinitionsFile(REELLES).read()
        self._stack = contextlib.ExitStack()
        self.start()

    def start(self):
        self.store = TripStore(self.root, self.defs)
        self._stack = contextlib.ExitStack()
        self.ingest = self._stack.enter_context(ingest_server(self.store))
        self.dash = make_server(SessionStore(self.sessions, self.defs), "127.0.0.1", 0)
        threading.Thread(target=self.dash.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
        self._stack.callback(self.dash.server_close)
        self._stack.callback(self.dash.shutdown)

    def stop(self):
        self._stack.close()

    def restart(self):
        self.stop()
        self.start()

    def get(self, path):
        """A page's request: the JSON the dashboard answers."""
        conn = http.client.HTTPConnection("127.0.0.1", self.dash.server_address[1], timeout=30)
        conn.request("GET", path, headers={"Accept-Encoding": "gzip"})
        response = conn.getresponse()
        raw = response.read()
        conn.close()
        assert response.status == 200, (path, response.status, raw)
        return json.loads(gzip.decompress(raw) if response.getheader("Content-Encoding") == "gzip" else raw)

    def trips(self):
        return self.get("/api/sessions")["sessions"]

    def settle(self, later=0.0):
        """The silence that closes trips, without waiting for it."""
        self.ingest.cutting.join()
        self.ingest.cutting.settle(time.time() + SETTLE_SECONDS + 1 + later)
        self.ingest.cutting.join()


class Board:
    """The board's upload: batches in order, the next one only when the previous one is acknowledged."""

    def __init__(self, nas, card=CARD_ID):
        self.nas, self.card_id, self.card = nas, card, f"{card:08x}"
        self.pending = b""
        self.first = 1

    def record(self, body, session=1):
        """A capture written to the microSD, not sent."""
        following = self.first + len(self.pending) // SECTOR_SIZE
        self.pending += sectors(body, following, session, self.card_id)[0]

    def send_one(self):
        """One batch: True once acknowledged; on any failure the sectors stay on the board."""
        batch = self.pending[: BATCH * SECTOR_SIZE]
        count, sha = len(batch) // SECTOR_SIZE, hashlib.sha256(batch).hexdigest()
        path = f"/api/archive?card={self.card}&first={self.first}&count={count}&sha256={sha}&boot=7&uptime_ms=900000"
        conn = http.client.HTTPConnection("127.0.0.1", self.nas.ingest.server_address[1], timeout=30)
        try:
            conn.request("PUT", path, body=batch, headers={"Authorization": f"Bearer {BOARD_TOKEN}"})
            response = conn.getresponse()
            ack = json.loads(response.read())
        except (OSError, http.client.HTTPException):
            return False
        finally:
            conn.close()
        if response.status != 200 or ack["sha256"] != sha:
            return False
        sent = ack["next"] - self.first
        self.first, self.pending = ack["next"], self.pending[sent * SECTOR_SIZE :]
        return True

    def send(self):
        while self.pending:
            assert self.send_one()


@pytest.fixture
def nas(tmp_path):
    service = Nas(tmp_path / "data")
    yield service
    service.stop()


def test_trips_made_out_of_reach_arrive_together_each_at_its_own_time(nas):
    """Two days without a known network, then everything in one contact."""
    board = Board(nas)
    starts = [NOW - 2 * 86400, NOW - 86400, NOW - 3600]
    for session, start in enumerate(starts, 1):
        board.record(capture(drive(anchored_at=start), session=session, boot=session), session)
    board.send()
    nas.settle()
    trips = nas.trips()
    assert [t["t0"] for t in reversed(trips)] == pytest.approx(starts, abs=1)
    assert not any(t["incomplete"] for t in trips)
    assert [t["distance_km"] for t in trips] == pytest.approx([1.33] * 3, abs=0.02)
    assert nas.get("/api/overall")["trips"][0]["id"] in {t["id"] for t in trips}


def test_upload_cut_in_the_middle_then_finished_at_the_next_contact(nas):
    """The car leaves the network mid-upload: the trip shows as incomplete, then whole."""
    board = Board(nas)
    board.record(capture(drive(minutes=25, anchored_at=NOW)))
    assert board.send_one()
    nas.ingest.cutting.join()
    (half,) = nas.trips()
    assert half["incomplete"] and half["duration_s"] < 25 * 60
    nas.settle()  # the silence closes it; the next contact reopens it
    board.send()
    nas.settle()
    (whole,) = nas.trips()
    assert not whole["incomplete"] and whole["id"] == half["id"]
    assert whole["duration_s"] == pytest.approx(25 * 60, abs=2)
    assert len(nas.get(f"/api/session/{whole['id']}/data")["signals"]["rpm_can"]["t"]) > 0


def test_new_microsd_card_starts_its_own_numbering(nas):
    """A replaced or reformatted card: another identifier, sectors from 1 again. Nothing is taken for a duplicate."""
    for card, start in ((CARD_ID, NOW - 86400), (0xCAFE0001, NOW)):
        board = Board(nas, card)
        board.record(capture(drive(anchored_at=start)))
        board.send()
        nas.settle()
    assert [t["t0"] for t in nas.trips()] == pytest.approx([NOW, NOW - 86400], abs=1)


def _full_disk(*_args, **_kwargs):
    raise OSError(errno.ENOSPC, "No space left on device")


def test_disk_full_while_storing_keeps_the_sectors_on_the_board(nas, monkeypatch):
    board = Board(nas)
    board.record(capture(drive(anchored_at=NOW)))
    held = len(board.pending)
    with monkeypatch.context() as broken:
        broken.setattr(AtomicFile, "write", _full_disk)
        assert not board.send_one()
    assert len(board.pending) == held and nas.trips() == []
    board.send()
    nas.settle()
    (trip,) = nas.trips()
    assert trip["duration_s"] == pytest.approx(120, abs=2)


@pytest.mark.parametrize("restarted", [True, False])
def test_disk_full_while_cutting_the_trip_comes_back_whole(nas, monkeypatch, restarted):
    """The archive is acknowledged, the trip could not be written: it is rebuilt from the archive, nothing is lost."""
    board = Board(nas)
    board.record(capture(drive(minutes=25, anchored_at=NOW)))
    with monkeypatch.context() as broken:
        broken.setattr(LiveSession, "write", _full_disk)
        assert board.send_one()
        nas.ingest.cutting.join()
    if restarted:
        nas.restart()
    board.send()
    if not restarted:
        nas.settle(RETRY_SECONDS)
    nas.settle()
    (trip,) = nas.trips()
    assert not trip["incomplete"] and trip["duration_s"] == pytest.approx(25 * 60, abs=2)


def test_chunk_waiting_while_the_cutting_is_taken_up_again_counted_once(tmp_path, monkeypatch):
    """The archive already holds it when the recovery reads its files: cut then, skipped when its turn comes."""
    store = TripStore(tmp_path / "data", DefinitionsFile(REELLES).read())
    raw, _ = sectors(capture(drive(minutes=25, anchored_at=NOW)), 1)
    card, half, at = f"{CARD_ID:08x}", BATCH * SECTOR_SIZE, time.time()
    with monkeypatch.context() as broken:
        broken.setattr(LiveSession, "write", _full_disk)
        with pytest.raises(OSError, match="No space"):
            store.receive_archive(card, 1, raw[:half], now=at)
    waiting = store.archive.receive(card, BATCH + 1, raw[half:])
    store.settle(at + RETRY_SECONDS)
    store.cut(card, waiting.written, now=at + RETRY_SECONDS)
    store.settle(at + RETRY_SECONDS + SETTLE_SECONDS)
    (published,) = store.sessions.glob("*.bin")
    sent = TripParser.parse(capture(drive(minutes=25, anchored_at=NOW))).frames
    assert [f.can_id for f in TripParser.parse(published.read_bytes()).frames] == [f.can_id for f in sent]


def test_disk_full_at_the_end_of_a_trip_published_once_there_is_room(nas, monkeypatch):
    """Nothing more comes from the board: the service takes the trip up again by itself, at intervals."""
    board = Board(nas)
    board.record(capture(drive(anchored_at=NOW)))
    board.send()
    with monkeypatch.context() as broken:
        broken.setattr(TripRebuilder, "write", _full_disk)
        nas.settle()
        assert [t["incomplete"] for t in nas.trips()] == [True]
        nas.settle(RETRY_SECONDS)  # tried again, still no room
    nas.settle(RETRY_SECONDS * 2)
    nas.settle(RETRY_SECONDS * 2)  # the trip is open again: closed by the next silence
    (trip,) = nas.trips()
    assert not trip["incomplete"] and trip["duration_s"] == pytest.approx(120, abs=2)
    assert len(list(nas.sessions.glob("*.bin"))) == 1


def test_new_definitions_mark_then_recompute_an_old_trip(nas):
    """A signal is added: trips say they are older, `redecode` brings them up to date, All trips follows."""
    board = Board(nas)
    board.record(capture(drive(anchored_at=NOW)))
    board.send()
    nas.settle()
    (trip,) = nas.trips()
    newer = nas.root / "definitions.yaml"
    newer.write_text(
        REELLES.read_text(encoding="utf-8").replace(DefinitionsFile(REELLES).read().version, "2099-01-01.1"),
        encoding="utf-8",
    )
    nas.defs = DefinitionsFile(newer).read()
    nas.restart()
    assert nas.trips()[0]["stale_defs"]
    assert main(["redecode", str(nas.sessions / f"{trip['id']}.log"), "--defs", str(newer)]) == 0
    (fresh,) = nas.trips()
    assert fresh["redecoded"] and not fresh["stale_defs"]
    assert fresh["distance_km"] == pytest.approx(trip["distance_km"])
    assert nas.get("/api/overall")["totals"]["distance_km"] == pytest.approx(trip["distance_km"], abs=0.01)


def test_dashboard_read_while_trips_arrive(nas):
    """Pages opened during an upload: every answer is a whole one."""
    board = Board(nas)
    for session in (3, 2, 1):
        board.record(
            capture(drive(minutes=6, anchored_at=NOW - session * 3600), session=session, boot=session), session
        )
    errors, done = [], threading.Event()

    def browse():
        while not done.is_set():
            try:
                for trip in nas.trips():
                    nas.get(f"/api/session/{trip['id']}/stats")
                    nas.get(f"/api/session/{trip['id']}/data")
                nas.get("/api/overall")
            except Exception as exc:
                errors.append(repr(exc))

    reader = threading.Thread(target=browse)
    reader.start()
    board.send()
    nas.settle()
    done.set()
    reader.join()
    assert errors == []
    assert len(nas.trips()) == 3


def test_stationary_capture_listed_apart_and_left_out_of_all_trips(nas):
    """Engine running in the car park, an OTA or a test at home."""
    board = Board(nas)
    board.record(capture(b"".join(moteur(100, 800 + k % 9) for k in range(600)) + anchor(NOW + 60)))
    board.send()
    nas.settle()
    (trip,) = nas.trips()
    assert trip["kind"] == "stopped"
    assert nas.get("/api/overall")["trips"] == []
