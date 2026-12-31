"""The NAS as it is used: the board's client on the reception service, a browser on the dashboard, same folder.

Each scenario is something that happened on the car or the NAS, or is likely to. Both services run over HTTP, as their
containers do; what the board sends comes from `tripdata`, or from real trips for `test_reference_trips.py`.
"""

import contextlib
import errno
import hashlib
import http.client
import json
import threading
import time

import pytest
from dashdata import get_json, serve_dashboard
from tripdata import (
    BOARD_TOKEN,
    CARD_ID,
    DEFINITIONS,
    SECTOR_SIZE,
    TripStore,
    anchor,
    call,
    capture,
    engine,
    frame,
    ingest_server,
    other,
    sectors,
)

from dcipher.infrastructure import library
from dcipher.infrastructure.background import RETRY_S
from dcipher.infrastructure.definitions import read_definitions

BATCH = 64  # sectors the board sends at a time
NOW = float(int(time.time()) - 86400)  # yesterday: a time ahead of the NAS is refused


def drive(minutes=2, anchored_at=None):
    """Around 1600 rpm and 40 km/h, both moving every second; with the time known 10 s after the start, if given."""
    seconds = [
        b"".join(
            engine(100, 1600 + s % 7) + frame(0, 0x354, (4000 + s % 5).to_bytes(2, "big")) + other(0) for _ in range(10)
        )
        for s in range(60 * minutes)
    ]
    if anchored_at is not None:
        seconds.insert(10, anchor(0, anchored_at + 10))
    return b"".join(seconds)


class Nas:
    """The two services over one data folder, restartable."""

    def __init__(self, root):
        self.root = root
        self.sessions = root / "sessions"
        self.defs = read_definitions(DEFINITIONS)
        self.start()

    def start(self):
        self.store = TripStore(self.root, self.defs)
        self._stack = contextlib.ExitStack()
        self.ingest = self._stack.enter_context(ingest_server(self.store))
        self.dash = self._stack.enter_context(serve_dashboard(self.sessions, self.defs))

    def stop(self):
        self._stack.close()

    def restart(self):
        self.stop()
        self.start()

    def get(self, path):
        return get_json(self.dash, path)

    def trips(self):
        return self.get("/api/sessions")["sessions"]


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
        """Everything, then a status that no longer speaks of an upload: the NAS makes the trips."""
        while self.pending:
            assert self.send_one()
        assert call(self.nas.ingest, "POST", "/api/device", b'{"state": "idle"}')[0] == 200
        self.nas.store.make_trips()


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
    trips = nas.trips()
    assert [t["t0"] for t in reversed(trips)] == pytest.approx(starts, abs=1)
    assert [t["distance_km"] for t in trips] == pytest.approx([1.33] * 3, abs=0.02)
    assert nas.get("/api/overall")["trips"][0]["id"] in {t["id"] for t in trips}


def test_upload_cut_in_the_middle_then_finished_at_the_next_contact(nas):
    """The car leaves the network mid-upload: what came is a trip, whole after the next contact."""
    board = Board(nas)
    board.record(capture(drive(minutes=25, anchored_at=NOW)))
    assert board.send_one() and nas.trips() == []
    nas.store.make_trips()  # the silence of the board
    (part,) = nas.trips()
    assert part["duration_s"] < 25 * 60
    board.send()
    (whole,) = nas.trips()
    assert whole["id"] == part["id"] and whole["duration_s"] == pytest.approx(25 * 60, abs=2)
    assert len(nas.get(f"/api/session/{whole['id']}/data")["signals"]["rpm_can"]["t"]) > 0


def test_new_microsd_card_starts_its_own_numbering(nas):
    """A replaced or reformatted card: another identifier, sectors from 1 again. Nothing is taken for a duplicate."""
    for card, start in ((CARD_ID, NOW - 86400), (0xCAFE0001, NOW)):
        board = Board(nas, card)
        board.record(capture(drive(anchored_at=start)))
        board.send()
    assert [t["t0"] for t in nas.trips()] == pytest.approx([NOW, NOW - 86400], abs=1)


def _full_disk(*_args, **_kwargs):
    raise OSError(errno.ENOSPC, "No space left on device")


def test_disk_full_while_storing_keeps_the_sectors_on_the_board(nas, monkeypatch):
    board = Board(nas)
    board.record(capture(drive(anchored_at=NOW)))
    held = len(board.pending)
    with monkeypatch.context() as broken:
        broken.setattr("dcipher.infrastructure.archive.write_atomically", _full_disk)
        assert not board.send_one()
    assert len(board.pending) == held and nas.trips() == []
    board.send()
    (trip,) = nas.trips()
    assert trip["duration_s"] == pytest.approx(120, abs=2)


@pytest.mark.parametrize("restarted", [True, False])
def test_disk_full_while_making_a_trip_nothing_is_lost(nas, monkeypatch, restarted):
    """Nothing more comes from the board: the service makes the trip by itself once there is room."""
    board = Board(nas)
    board.record(capture(drive(anchored_at=NOW)))
    with monkeypatch.context() as broken:
        broken.setattr(library, "write_trip_file", _full_disk)
        board.send()
    assert nas.trips() == []
    if restarted:
        nas.restart()
    else:
        nas.store.trips._clock = lambda: time.monotonic() + RETRY_S
    nas.store.make_trips()
    (trip,) = nas.trips()
    assert trip["duration_s"] == pytest.approx(120, abs=2) and trip["started"].endswith("+00:00")


def test_new_definitions_show_the_old_trips_then_make_them_again(nas):
    """An update of the NAS: the trips stay visible all along, and end up made with the new definitions."""
    board = Board(nas)
    board.record(capture(drive(anchored_at=NOW)))
    board.send()
    (trip,) = nas.trips()
    data = nas.get(f"/api/session/{trip['id']}/data")["signals"]
    newer = nas.root / "definitions.yaml"
    text = DEFINITIONS.read_text(encoding="utf-8")
    newer.write_text(text.replace(nas.defs.version, "2099-01-01.1"), encoding="utf-8")
    nas.defs = read_definitions(newer)
    nas.restart()
    assert nas.trips() == [trip] and nas.get(f"/api/session/{trip['id']}/data")["signals"] == data
    before = nas.get("/api/overall")
    nas.store.make_trips()
    (fresh,) = nas.trips()
    assert fresh["defs_version"] == "2099-01-01.1" and fresh["revision"] != trip["revision"]
    assert {**fresh, "defs_version": "", "revision": ""} == {**trip, "defs_version": "", "revision": ""}
    assert nas.get("/api/overall") == before


def test_dashboard_read_while_trips_arrive(nas):
    """Pages opened during an upload: every answer is a whole one."""
    board = Board(nas)
    for session in (3, 2, 1):
        body = capture(drive(minutes=6, anchored_at=NOW - session * 3600), session=session, boot=session)
        board.record(body, session)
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
    done.set()
    reader.join()
    assert errors == []
    assert len(nas.trips()) == 3


def test_stationary_capture_listed_apart_and_left_out_of_all_trips(nas):
    """Engine running in the car park, an OTA or a test at home."""
    board = Board(nas)
    board.record(capture(b"".join(engine(100, 800 + k % 9) for k in range(600)) + anchor(0, NOW + 60)))
    board.send()
    (trip,) = nas.trips()
    assert trip["kind"] == "stopped"
    assert nas.get("/api/overall")["trips"] == []
